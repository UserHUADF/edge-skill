#!/usr/bin/env python3
"""只读比较 DOCX 的部件和外层段落，定位局部修改并可严格检查范围。"""
import argparse
from hashlib import sha256
from pathlib import Path
from xml.parsers import expat
from zipfile import BadZipFile, ZipFile

MAIN = "word/document.xml"
PARAGRAPHS = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main}p",
    "http://purl.oclc.org/ooxml/wordprocessingml/main}p",
}


def read_docx(path):
    with ZipFile(path) as z:
        names = z.namelist()
        if len(names) != len(set(names)) or MAIN not in names or "[Content_Types].xml" not in names:
            raise ValueError("不是可比较的 DOCX，或压缩包内有同名项")
        parts = {name: sha256(z.read(name)).digest() for name in names if name != MAIN}
        return parts, z.read(MAIN)


def split_paragraphs(data):
    """按原始 UTF-8 字节切片。表格内段落独立计数，文本框内层段落随外层一起算。"""
    data.decode("utf-8-sig")
    if b"\x00" in data:
        raise ValueError("仅支持 UTF-8 主文 XML")
    xml = expat.ParserCreate(namespace_separator="}")
    depth = first = 0
    spans, labels, current = [], [], []

    def forbid_dtd(*_):
        raise ValueError("不解析含 DTD 的文档")

    def begin(name, attrs):
        nonlocal depth, first
        if name in PARAGRAPHS:
            if not depth:
                first = xml.CurrentByteIndex
                current.clear()
            depth += 1

    def characters(value):
        if depth:
            current.append(value)

    def end(name):
        nonlocal depth
        if name not in PARAGRAPHS:
            return
        depth -= 1
        if not depth:
            pos = xml.CurrentByteIndex
            # 空元素结束事件已在 '/>' 之后。普通结束事件位于 '</w:p>' 起始处。
            if data[pos - 2:pos] != b"/>":
                if data[pos:pos + 2] != b"</":
                    raise ValueError("无法安全识别段落边界")
                pos = data.index(b">", pos) + 1
            elif data[pos:pos + 2] == b"</":
                # 普通段落的最后一个子节点也可能是空元素。
                closing = data[pos + 2:data.index(b">", pos)].strip()
                opening = data[first + 1:data.index(b">", first)].split()[0].rstrip(b"/")
                if closing == opening:
                    pos = data.index(b">", pos) + 1
            spans.append((first, pos))
            labels.append(''.join(''.join(current).split()))

    xml.StartDoctypeDeclHandler = forbid_dtd
    xml.StartElementHandler = begin
    xml.EndElementHandler = end
    xml.CharacterDataHandler = characters
    xml.Parse(data, True)
    if not spans:
        raise ValueError("未识别主文段落")
    gaps, paras, prev = [], [], 0
    for start, stop in spans:
        gaps.append(data[prev:start])
        paras.append(data[start:stop])
        prev = stop
    gaps.append(data[prev:])
    return gaps, paras, labels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path, help="原 DOCX")
    parser.add_argument("after", type=Path, help="副本 DOCX")
    parser.add_argument("--allow", nargs="+", type=int, metavar="N",
                        help="严格要求只有这些主文外层段落变化，按 XML 顺序从 1 开始")
    parser.add_argument("--find", action="append", default=[], metavar="TEXT",
                        help="用原稿短语定位段落号，忽略空白。可重复指定。")
    args = parser.parse_args()
    if args.before.samefile(args.after):
        raise ValueError("请指定不同的原稿和副本")
    left, old = read_docx(args.before)
    right, new = read_docx(args.after)
    parts = sorted(n for n in left.keys() | right.keys() if left.get(n) != right.get(n))
    gaps0, paras0, labels = split_paragraphs(old)
    gaps1, paras1, _ = split_paragraphs(new)
    for n, term in enumerate(args.find, 1):
        phrase = "".join(term.split())
        if not phrase:
            raise ValueError("定位短语不能为空")
        print("原稿定位", n, [i for i, row in enumerate(labels, 1) if phrase in row])
    print("主文以外的变更部件", ", ".join(parts) or "无")
    print("主文外层段落数", len(paras0), "→", len(paras1))
    if len(paras0) != len(paras1):
        print("段落数变化。按章节和语义锚点核对，无法按位置认证。")
        return 1 if args.allow is not None else 0
    changed = {i for i, (x, y) in enumerate(zip(paras0, paras1), 1) if x != y}
    print("按位置变化的段落", sorted(changed))
    print("段落外 XML", "相同" if gaps0 == gaps1 else "有变化")
    if args.allow is None:
        print("仅报告差异。内容、公式含义和实际版面需另行核对。")
        return 0
    allowed = set(args.allow)
    if not all(1 <= i <= len(paras0) for i in allowed):
        raise ValueError("许可序号超出范围")
    if parts or gaps0 != gaps1 or changed != allowed:
        print("范围未通过。额外变更", sorted(changed - allowed), "应改未变", sorted(allowed - changed))
        return 1
    print("范围通过。仍需核对获准段落内部的改动。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, BadZipFile, ValueError, expat.ExpatError, RuntimeError) as err:
        raise SystemExit(f"无法核验。{err}") from None
