#!/usr/bin/env python3
"""按指定次序检查正文与完整附录。只有传入 --zip 才新建压缩包。"""
import argparse
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryFile
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile
import shutil


def fingerprint(stream):
    h = sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        h.update(block)
    return h.hexdigest()


def file_hash(path):
    with path.open("rb") as f:
        return fingerprint(f)


def check_docx(path):
    with ZipFile(path) as z:
        names = z.namelist()
        if len(names) != len(set(names)) or not {"word/document.xml", "[Content_Types].xml"} <= set(names):
            raise ValueError(f"DOCX 结构不完整或有同名项 {path.name}")
        if z.testzip() is not None:
            raise ValueError(f"DOCX 内部校验失败 {path.name}")
        xml = z.read("word/document.xml")
        if b"<!DOCTYPE" in xml.upper():
            raise ValueError("不解析含 DTD 的文档")
        root = ET.fromstring(xml)
        if root.find("{*}body") is None:
            raise ValueError(f"DOCX 缺主文 {path.name}")
    return "DOCX 主文结构和内部校验通过"


def check_pdf(path):
    with path.open("rb") as f:
        if f.read(5) != b"%PDF-":
            raise ValueError(f"缺少 PDF 文件头 {path.name}")
        f.seek(max(0, path.stat().st_size - 2048))
        if b"%%EOF" not in f.read():
            raise ValueError(f"缺少 PDF 结束标志 {path.name}")
    try:
        from pypdf import PdfReader
    except ImportError:
        return "仅检查 PDF 头尾，未解析页数，需另行打开核对"
    try:
        with path.open("rb") as f:
            pdf = PdfReader(f)
            pages = len(pdf.pages)
            if not pages:
                raise ValueError("页数为零")
            for page in pdf.pages:
                if page.mediabox.width <= 0 or page.mediabox.height <= 0:
                    raise ValueError("页面尺寸异常")
        return f"PDF 可读取，共 {pages} 页"
    except Exception as exc:
        raise ValueError(f"PDF 未通过解析 {path.name}，{exc}") from exc


def verify_package(stream, expected):
    with ZipFile(stream) as z:
        if z.namelist() != list(expected):
            raise ValueError("压缩包条目或次序异常")
        for name, digest in expected.items():
            with z.open(name) as f:
                if fingerprint(f) != digest:
                    raise ValueError(f"包内文件与输入不一致 {name}")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for role in ("main_docx", "main_pdf", "appendix_docx", "appendix_pdf"):
        cli.add_argument(role, type=Path)
    cli.add_argument("--zip", type=Path, dest="target", help="新 ZIP 路径，不覆盖已有文件")
    args = cli.parse_args()
    files = {
        "01_正文.docx": args.main_docx,
        "01_正文.pdf": args.main_pdf,
        "02_完整电子附录.docx": args.appendix_docx,
        "02_完整电子附录.pdf": args.appendix_pdf,
    }
    dst = args.target
    if dst is not None and (dst.suffix.lower() != ".zip" or dst.exists() or dst.is_symlink()):
        raise ValueError("输出须为尚不存在的 .zip 文件")
    expected = {}
    for name, src in files.items():
        ext = Path(name).suffix
        if not src.is_file() or src.suffix.lower() != ext:
            raise ValueError(f"请核对输入 {name}，实际为 {src}")
        digest = file_hash(src)
        if digest in expected.values():
            raise ValueError("输入文件内容重复，请检查正文和附录的配对")
        status = check_docx(src) if ext == ".docx" else check_pdf(src)
        expected[name] = digest
        print(f"{name} ← {src.name} | {status} | SHA-256 {digest}")
    print("请按题名、版次、修订位置和版面另核配对关系。")
    if dst is None:
        print("只读检查结束，未打包。")
        return
    with TemporaryFile(mode="w+b", dir=dst.parent) as tmp:
        with ZipFile(tmp, "w", compression=ZIP_DEFLATED, compresslevel=6) as package:
            for name, src in files.items():
                package.write(src, name)
        tmp.seek(0)
        verify_package(tmp, expected)
        for name, src in files.items():
            if file_hash(src) != expected[name]:
                raise ValueError("打包期间输入有变化，请重新核对")
        tmp.seek(0)
        with dst.open("xb") as output:
            shutil.copyfileobj(tmp, output)
    verify_package(dst, expected)
    print("四个条目逐项核对通过，已新建", dst)


if __name__ == "__main__":
    try:
        main()
    except (OSError, BadZipFile, ValueError, ET.ParseError, RuntimeError) as err:
        raise SystemExit(f"未完成，请勿交付未核验的压缩包。{err}") from None
