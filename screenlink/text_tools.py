from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import sys
import tempfile
import threading
import unicodedata
from urllib.request import Request, urlopen
from zipfile import ZipFile


class TranslationModelRequired(RuntimeError):
    pass


@dataclass(frozen=True)
class TranslationResult:
    text: str
    kept_original_lines: int = 0


ocr_lock = threading.Lock()
translation_lock = threading.Lock()
ARGOS_MODELS = {
    ("en", "zh"): ("5943ac1866209da4a4d265445285a934b31d392b",
                   "433e7c4f034d87fbe2353161e05f18646d7999452f801a4e1f0378522b9850ab", 70_743_021),
    ("zh", "en"): ("fc8134ef43166a1f092e436eea064352d99ed748",
                   "62e7af5a3a48b530e47b7b3e5c78c2de79073ecd815750d2bf3ab35b4a67da2d", 74_481_402),
}
REQUIRED = {"metadata.json", "sentencepiece.model", "model/model.bin", "model/config.json"}
MODEL_FILES = REQUIRED | {"model/shared_vocabulary.json", "model/source_vocabulary.json", "model/target_vocabulary.json",
                          "model/shared_vocabulary.txt", "model/source_vocabulary.txt", "model/target_vocabulary.txt",
                          "model/vocabulary.txt", "model/vocabulary.json", "model/vmap.txt", "README.md", "LICENSE"}
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U0002fa1f]")
ENGLISH_WORD = re.compile(r"[A-Za-z]+")


def _language_counts(text):
    normalized = unicodedata.normalize("NFKC", text)
    return {"zh": len(HAN.findall(normalized)), "en": len(ENGLISH_WORD.findall(normalized))}


def detect_source_language(text):
    counts = _language_counts(text)
    if not any(counts.values()):
        return None
    return "zh" if counts["zh"] >= counts["en"] else "en"


def _translation_directory():
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path.home() / "Library" / "Application Support"
    return base / "ScreenLink" / "Translation"


@lru_cache(maxsize=1)
def _recognizer():
    from rapidocr import RapidOCR

    return RapidOCR(params={"Global.log_level": "error", "EngineConfig.onnxruntime.intra_op_num_threads": 2,
                            "EngineConfig.onnxruntime.inter_op_num_threads": 1})


def recognize(png):
    with ocr_lock:
        result = _recognizer()(png)
    return "\n".join(result.txts or ())


def _model_ready(directory):
    return all((directory / name).is_file() for name in REQUIRED)


def _download_model(source, target, destination, notify):
    revision, checksum, size = ARGOS_MODELS[source, target]
    name = f"translate-{source}_{target}-1_9.argosmodel"
    mirror = (f"https://huggingface.co/TiberiuCristianLeon/Argostranslate/resolve/{revision}/{name}"
              f"?download=true&v={secrets.token_hex(6)}")
    official = f"https://data.argosopentech.com/argospm/v1/{name}"
    urls = (mirror, official) if source == "en" else (official, mirror)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
        stage = Path(temporary)
        archive_path = stage / "model.argosmodel"
        for url in urls:
            try:
                digest = hashlib.sha256()
                request = Request(url, headers={"User-Agent": "ScreenLink/1.0"})
                with urlopen(request, timeout=25) as response, archive_path.open("wb") as output:
                    while chunk := response.read(1024 * 1024):
                        output.write(chunk)
                        digest.update(chunk)
                        if output.tell() > size:
                            raise OSError("翻译模型超过预期大小")
                        if notify is not None:
                            notify(min(99, output.tell() * 100 // size))
                if digest.hexdigest() == checksum:
                    break
            except OSError:
                continue
        else:
            raise RuntimeError("无法下载或验证离线翻译模型，请检查网络后重试。")

        model_dir = stage / "files"
        with ZipFile(archive_path) as archive:
            for item in archive.infolist():
                parts = PurePosixPath(item.filename).parts
                relative = "/".join(parts[1:])
                if item.is_dir() or relative not in MODEL_FILES:
                    continue
                output_path = model_dir / relative
                output_path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(item) as content, output_path.open("xb") as output:
                    shutil.copyfileobj(content, output)
        if not _model_ready(model_dir):
            raise RuntimeError("下载的翻译模型不完整。")
        try:
            model_dir.rename(destination)
        except OSError:
            if not _model_ready(destination):
                raise


@lru_cache(maxsize=2)
def _translator(directory):
    from ctranslate2 import Translator
    from sentencepiece import SentencePieceProcessor

    metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    translator = Translator(str(directory / "model"), device="cpu", intra_threads=2)
    tokenizer = SentencePieceProcessor(model_proto=(directory / "sentencepiece.model").read_bytes())
    return translator, tokenizer, metadata.get("target_prefix")


def translate_text(text, source, target, install=False, *, notify=None):
    counts = _language_counts(text)
    if not any(counts.values()):
        raise ValueError("原文中没有可识别的中英文。请先检查提取结果。")
    if counts[source] * 4 < counts[target]:
        language = "中文" if target == "zh" else "英文"
        raise ValueError(f"原文主要是{language}。请切换翻译方向，或选择「自动识别中英文」。")
    with translation_lock:
        directory = _translation_directory() / f"{source}_{target}-1_9"
        if not _model_ready(directory):
            if not install:
                raise TranslationModelRequired()
            _download_model(source, target, directory, notify)
            if notify is not None:
                notify(100)
        translator, tokenizer, prefix = _translator(directory)
        translated = []
        kept_original_lines = 0
        for line in text.split("\n"):
            line_counts = _language_counts(line)
            if not line_counts[source] or line_counts[source] * 4 < line_counts[target]:
                translated.append(line)
                if not line_counts[target] and any(character.isalpha() for character in line):
                    kept_original_lines += 1
                continue
            sentences = re.split(r"(?<=[。！？])|(?<=[.!?])\s+", line)
            batch = []
            for sentence in sentences:
                tokens = tokenizer.encode(sentence, out_type=str)
                batch.extend(tokens[index:index + 120] for index in range(0, len(tokens), 120))
            prefixes = [[prefix]] * len(batch) if prefix else None
            results = translator.translate_batch(batch, target_prefix=prefixes, max_batch_size=16,
                                                 replace_unknowns=True)
            separator = "" if target == "zh" else " "
            prefix_length = 1 if prefix else 0
            translations = (tokenizer.decode(item.hypotheses[0][prefix_length:]).replace("▁", " ").strip()
                            for item in results)
            output = separator.join(translations)
            if "⁇" in output or "<unk>" in output or not detect_source_language(output):
                output = line
                kept_original_lines += 1
            translated.append(output)
        return TranslationResult("\n".join(translated), kept_original_lines)
