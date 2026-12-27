#!/usr/bin/env python3
"""初始化文献目录、列出文件指纹或统计阅读记录，不访问网络，不替代逐篇精读。"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import unquote, urlsplit

MINIMUM = 30
BIB = "研究主题 题名 作者 期刊 年份 来源链接 相关性 顶刊依据 全文文件 SHA256".split()
NOTE = "研究问题 方法与前提 主要发现 证据定位 适用边界 写法借鉴 拟用位置".split()
FIELDS = BIB + ["DOI", "同作编号", "状态"] + NOTE + ["备注"]
FORMATS = {".pdf", ".html", ".htm", ".xhtml", ".xml"}


def norm(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def textkey(text):
    return "".join(c for c in norm(text) if c.isalnum())


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def sample_scope(args):
    if args.minimum < MINIMUM or not args.topic.strip():
        raise ValueError("请填写研究主题，最低篇数不能少于 30")
    if any(not x.strip() for x in args.journal + args.author):
        raise ValueError("期刊和作者限制不能是空字符串")
    return dict(topic=args.topic.strip(), journals=args.journal, authors=args.author,
                minimum=args.minimum)


def init(args):
    p = args.directory
    scope = sample_scope(args)
    p.mkdir(parents=True, exist_ok=False)
    (p / "fulltext").mkdir()
    (p / "scope.json").write_text(json.dumps(scope, ensure_ascii=False, indent=2) + "\n",
                                  encoding="utf-8")
    with (p / "records.csv").open("x", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerow(FIELDS)
    print("已新建文献目录。请核实检索范围，下载全文并填写 records.csv。")


def fulltext_dir(folder):
    root = (folder / "fulltext").resolve(strict=True)
    if not root.is_dir() or not root.is_relative_to(folder.resolve()):
        raise ValueError("全文目录须位于当前文献目录内")
    return root


def hashes(folder):
    root = fulltext_dir(folder)
    for path in sorted(root.rglob("*")):
        if (path.suffix.lower() in FORMATS and path.resolve().is_relative_to(root)
                and path.is_file()):
            print(sha(path), path.relative_to(root).as_posix())


def file_ok(path):
    if path.suffix.lower() not in FORMATS or not path.is_file():
        return False
    with path.open("rb") as f:
        start = f.read(8192).lower()
        if path.suffix.lower() == ".pdf":
            f.seek(max(0, path.stat().st_size - 4096))
            return start.startswith(b"%pdf-") and b"%%EOF" in f.read()
        return any(t in start for t in (b"<html", b"<article", b"<body", b"<tei"))


def inspect(row, root, scope):
    if row["状态"] not in {"全文已核", "精读完成"}:
        raise ValueError("待核或受阻")
    missing = [k for k in BIB if not row[k]]
    if missing:
        raise ValueError("缺少 " + "、".join(missing))
    if norm(row["研究主题"]) != norm(scope["topic"]):
        raise ValueError("研究主题变化，需重核")
    if scope["journals"] and norm(row["期刊"]) not in scope["journals"]:
        raise ValueError("期刊不符")
    people = {norm(a) for a in row["作者"].split("|") if a.strip()}
    if not people or (scope["authors"] and not people.intersection(scope["authors"])):
        raise ValueError("作者不符")
    if not re.fullmatch(r"[12]\d{3}", row["年份"]):
        raise ValueError("年份须为四位数字")
    source = urlsplit(row["来源链接"])
    if source.scheme not in {"http", "https"} or not source.hostname or source.username:
        raise ValueError("缺少可核验的出版或存档链接")
    if Path(row["全文文件"]).is_absolute():
        raise ValueError("须填写相对全文目录的路径")
    path = (root / row["全文文件"]).resolve()
    if not path.is_relative_to(root) or not file_ok(path):
        raise ValueError("文件缺失、越界或格式待核")
    digest = sha(path)
    if digest != row["SHA256"].lower():
        raise ValueError("文件指纹已变化")
    title = textkey(row["题名"])
    if not title:
        raise ValueError("题名待核")
    keys = {("file", digest), ("title", title)}
    doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "",
                 norm(unquote(row["DOI"])))
    if not doi and source.hostname in {"doi.org", "dx.doi.org"}:
        doi = norm(unquote(source.path.lstrip("/")))
    if doi:
        if not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
            raise ValueError("请核实 DOI")
        keys.add(("doi", doi))
    if row["同作编号"]:
        keys.add(("work", norm(row["同作编号"])))
    return keys


def check(folder):
    scope = json.loads((folder / "scope.json").read_text(encoding="utf-8-sig"))
    if not isinstance(scope, dict) or not isinstance(scope.get("topic"), str) or not scope["topic"].strip():
        raise ValueError("研究主题无效")
    n = scope.get("minimum")
    if type(n) is not int or n < MINIMUM:
        raise ValueError("最低篇数须是至少 30 的整数")
    for field in ("journals", "authors"):
        if not isinstance(scope.get(field), list) or not all(
                isinstance(s, str) and s.strip() for s in scope[field]):
            raise ValueError(f"请核对 {field} 限定")
        scope[field] = {norm(s) for s in scope[field]}
    root = fulltext_dir(folder)
    groups = []
    total = eligible = 0
    with (folder / "records.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = csv.DictReader(f)
        if not rows.fieldnames or sorted(rows.fieldnames) != sorted(FIELDS):
            raise ValueError("清单列名不符，请使用初始化的表头")
        for row in rows:
            total += 1
            if None in row or None in row.values():
                raise ValueError(f"记录 {total} 列数不符")
            row = {k: v.strip() for k, v in row.items()}
            try:
                keys = inspect(row, root, scope)
            except (ValueError, OSError) as exc:
                print(f"记录 {total} 未计入。{exc}")
                continue
            eligible += 1
            gaps = [k for k in NOTE if not row[k]]
            finished = row["状态"] == "精读完成" and not gaps
            if row["状态"] == "精读完成" and gaps:
                print(f"记录 {total} 只计全文。精读缺少 " + "、".join(gaps))
            # 通过 DOI、题名、指纹或人工确认的同作编号合并不同版本，保留完整笔记。
            group = {"keys": keys, "read": finished, "rows": [total]}
            for existing in groups[:]:
                if existing["keys"] & keys:
                    keys.update(existing["keys"])
                    group["read"] |= existing["read"]
                    group["rows"].extend(existing["rows"])
                    groups.remove(existing)
            groups.append(group)
    for group in groups:
        if len(group["rows"]) > 1:
            print("合并为一篇，请复查版本", sorted(group["rows"]))
    done = sum(g["read"] for g in groups)
    print(f"研究主题 {scope['topic']}。候选 {total} 条，待核或不符合 {total-eligible} 条，"
          f"重复 {eligible-len(groups)} 条。")
    print(f"合格全文 {len(groups)} 篇，精读记录 {done}/{n} 篇，尚缺 {max(0, n-done)} 篇。")
    if done < n:
        print("未达标。继续补充全文和精读证据，暂不写稿。")
        return 1
    print("记录数量达标。仍需核实期刊层级、作者身份、全文和笔记，并完成跨论文对照。")
    return 0


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="cmd", required=True)
    for key, desc in (("init", "新建空白清单"), ("hashes", "列出全文指纹"), ("check", "统计进度")):
        cmd = sub.add_parser(key, help=desc)
        cmd.add_argument("directory", type=Path)
        if key == "init":
            cmd.add_argument("--topic", required=True)
            cmd.add_argument("--journal", action="append", default=[])
            cmd.add_argument("--author", action="append", default=[])
            cmd.add_argument("--minimum", type=int, default=MINIMUM)
    args = cli.parse_args()
    if args.cmd == "init":
        init(args)
    elif args.cmd == "hashes":
        hashes(args.directory)
    else:
        return check(args.directory)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, csv.Error, RuntimeError) as exc:
        print("无法完成检查。", exc)
        raise SystemExit(2) from None
