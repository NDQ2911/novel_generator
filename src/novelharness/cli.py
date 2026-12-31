"""Command line interface for novelharness."""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path

import httpx

from .beats import suggest_beats
from .checks import run_check
from .config import Config, load_config, load_dotenv
from .context import build_base_context, render_context_summary
from .errors import HarnessError, StateProposalError
from .finalize import FilePatch, finalize_chapter, pending_warning
from .index import rebuild_index
from .providers import LLMClient
from .retrieval import SearchIndex
from .rewrite import rewrite_chapter
from .runs import RunLog
from .scaffold import init_project
from .story import Story
from .writer import write_chapter

PROMPT_NAMES = (
    "write", "lookup", "check", "reader", "rewrite", "summarize", "state-update", "beats",
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="novel", description="Folder harness viết tiểu thuyết cá nhân")
    parser.add_argument("--root", help="Thư mục gốc của dự án (mặc định: thư mục hiện tại)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Khởi tạo dự án (config, prompts, story mẫu)")
    sub.add_parser("doctor", help="Kiểm tra cấu hình, prompt, key và kết nối Ollama")
    sub.add_parser("index", help="Dựng lại story/index.md và cache mục lục")

    p = sub.add_parser("context", help="In bản tóm tắt ngữ cảnh sẽ nạp cho chương")
    p.add_argument("--chapter", type=int, required=True)

    p = sub.add_parser("write", help="Viết bản nháp chương")
    p.add_argument("--chapter", type=int, required=True)
    p.add_argument("--lookup", choices=("auto", "off"), default="auto")
    p.add_argument("--dry-run", action="store_true")

    p = sub.add_parser("check", help="Kiểm tra bản nháp chương")
    p.add_argument("--chapter", type=int, required=True)
    p.add_argument("--rewrite", action="store_true")
    p.add_argument("--reader", action="store_true", help="Thêm một lượt đọc như độc giả (tuỳ chọn)")

    p = sub.add_parser("rewrite", help="Viết lại bản nháp theo lỗi kiểm tra")
    p.add_argument("--chapter", type=int, required=True)
    p.add_argument("--force", action="store_true")

    p = sub.add_parser("finalize", help="Chốt chương và cập nhật trạng thái truyện")
    p.add_argument("--chapter", type=int, required=True)
    p.add_argument("--yes", action="store_true")
    p.add_argument("--skip-state", action="store_true")
    p.add_argument("--state-only", action="store_true")

    p = sub.add_parser("beats", help="Đề xuất beat cho chương")
    p.add_argument("--chapter", type=int, required=True)
    p.add_argument("--arc", type=int, default=None)

    p = sub.add_parser("search", help="Tìm kiếm trong hồ sơ truyện")
    p.add_argument("query")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--all", dest="all", action="store_true",
                   help="Tìm cả ngoài canon (ghi chú, nháp, beats, sự kiện, chat...)")

    p = sub.add_parser("serve", help="Chạy server API cục bộ (FastAPI) cho ứng dụng Flutter")
    p.add_argument("--port", type=int, default=8765, help="Cổng lắng nghe (mặc định: 8765)")
    p.add_argument(
        "--library",
        default=str(Path.home() / "Documents" / "NovelHarness"),
        help="Thư mục thư viện truyện (mặc định: ~/Documents/NovelHarness)",
    )
    p.add_argument("--token", default=None, help="Token xác thực (mặc định: tự sinh mỗi lần chạy)")
    p.add_argument(
        "--home",
        default=None,
        help="Thư mục app-local chứa runtime.json và log (mặc định: tự động)",
    )

    return parser


def _check_ollama(base_url: str) -> str:
    try:
        resp = httpx.get(f"{base_url.rstrip('/')}/models", timeout=3.0)
        if resp.status_code >= 400:
            return f"không kết nối được (HTTP {resp.status_code})"
        return "ok"
    except Exception as exc:  # noqa: BLE001 - chỉ báo trạng thái kết nối
        return f"không kết nối được ({exc})"


def _story(cfg: Config) -> Story:
    return Story(cfg.story_dir)


def _search(cfg: Config) -> SearchIndex:
    return SearchIndex(cfg.cache_dir / "search.sqlite")


def _print_pending(cfg: Config) -> None:
    warning = pending_warning(cfg.cache_dir)
    if warning:
        print(f"Cảnh báo: {warning}")


def _cmd_init(root: Path, args: argparse.Namespace) -> int:
    created = init_project(root)
    cfg = load_config(root)
    story = _story(cfg)
    rebuild_index(story, cfg)
    print(f"Đã khởi tạo {len(created)} file mới tại {root}")
    return 0


def _cmd_doctor(root: Path, args: argparse.Namespace) -> int:
    cfg = load_config(root)
    print("config: OK")
    ok = True

    missing = [name for name in PROMPT_NAMES if not (root / "prompts" / f"{name}.md").exists()]
    if missing:
        ok = False
        print(f"prompts: THIẾU {', '.join(missing)}")
    else:
        print(f"prompts: OK ({len(PROMPT_NAMES)}/{len(PROMPT_NAMES)})")

    writer_model = cfg.require_model("writer")
    writer_provider = cfg.provider_for(writer_model)

    for role, model in cfg.models.items():
        provider = cfg.providers.get(model.provider)
        env = provider.api_key_env if provider is not None else ""
        if env:
            status = "đã đặt" if os.environ.get(env) else "THIẾU"
            print(f"{role}: {model.provider} / {model.name} — key {env}: {status}")
        else:
            print(f"{role}: {model.provider} / {model.name}")

    for name, provider in cfg.providers.items():
        if not provider.api_key_env:
            print(f"provider {name}: {_check_ollama(provider.base_url)}")

    if writer_provider.api_key_env and not os.environ.get(writer_provider.api_key_env):
        ok = False
    return 0 if ok else 1


def _cmd_index(root: Path, args: argparse.Namespace) -> int:
    cfg = load_config(root)
    story = _story(cfg)
    text = rebuild_index(story, cfg)
    print(f"Đã dựng lại mục lục ({len(text.splitlines())} dòng): {story.index_md}")
    return 0


def _cmd_context(root: Path, args: argparse.Namespace) -> int:
    cfg = load_config(root)
    story = _story(cfg)
    _print_pending(cfg)
    ctx = build_base_context(story, cfg, args.chapter, search=_search(cfg))
    print(render_context_summary(ctx, cfg))
    print("(Lượt lookup chưa chạy trong lệnh context.)")
    return 0


def _cmd_write(root: Path, args: argparse.Namespace) -> int:
    cfg = load_config(root)
    story = _story(cfg)
    _print_pending(cfg)
    search = _search(cfg)
    n = args.chapter
    if args.dry_run:
        ctx = build_base_context(story, cfg, n, search=search)
        print(render_context_summary(ctx, cfg))
        return 0

    client = LLMClient(cfg, runlog=RunLog(cfg.cache_dir, f"write-ch{n:03d}"))
    embedder = (lambda texts: client.embed("embed", texts)) if "embed" in cfg.models else None
    streaming = cfg.models["writer"].stream
    stream_out = (lambda d: print(d, end="", flush=True)) if streaming else None
    res = write_chapter(
        story, cfg, n, client=client, lookup=args.lookup, search=search,
        embedder=embedder, stream_out=stream_out,
    )
    if streaming:
        print()
    print(f"Đã lưu nháp: {res.draft_path}")
    for warning in res.warnings:
        print(f"Cảnh báo: {warning}")
    if cfg.check_auto:
        try:
            chk = run_check(story, cfg, n, client=client)
            print(f"Kiểm tra: {chk.conclusion} ({len(chk.issues)} lỗi) — {chk.report_path}")
        except HarnessError as exc:
            print(f"Bỏ qua kiểm tra: {exc}")
    return 0


def _cmd_check(root: Path, args: argparse.Namespace) -> int:
    cfg = load_config(root)
    story = _story(cfg)
    n = args.chapter
    client = LLMClient(cfg, runlog=RunLog(cfg.cache_dir, f"check-ch{n:03d}"))
    res = run_check(story, cfg, n, client=client, reader=args.reader)
    print(f"Kết luận: {res.conclusion} ({len(res.issues)} lỗi)")
    for issue in res.issues:
        print(f"- [{issue.source}/{issue.kind}] {issue.message}")
    for warning in res.warnings:
        print(f"Cảnh báo: {warning}")
    if res.report_path:
        print(f"Báo cáo: {res.report_path}")
    if args.rewrite and res.issues:
        rr = rewrite_chapter(story, cfg, n, client=client, issues=res.issues, search=_search(cfg))
        if rr is not None:
            print(f"Đã viết lại: {rr.draft_path}")
    return 0


def _cmd_rewrite(root: Path, args: argparse.Namespace) -> int:
    cfg = load_config(root)
    story = _story(cfg)
    n = args.chapter
    client = LLMClient(cfg, runlog=RunLog(cfg.cache_dir, f"rewrite-ch{n:03d}"))
    rr = rewrite_chapter(story, cfg, n, client=client, force=args.force, search=_search(cfg))
    if rr is None:
        print("Không có lỗi nào cần sửa; không viết lại (dùng --force để viết lại).")
        return 0
    print(f"Đã lưu nháp: {rr.draft_path}")
    for warning in rr.warnings:
        print(f"Cảnh báo: {warning}")
    return 0


def _ask(patch: FilePatch) -> bool:
    try:
        answer = input(f"Áp dụng [{patch.group}] {patch.path}? [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes", "có"}


def _cmd_finalize(root: Path, args: argparse.Namespace) -> int:
    cfg = load_config(root)
    story = _story(cfg)
    n = args.chapter
    search = _search(cfg)
    client = None
    if not args.skip_state:
        client = LLMClient(cfg, runlog=RunLog(cfg.cache_dir, f"finalize-ch{n:03d}"))
    confirm = None if args.yes else _ask
    res = finalize_chapter(
        story, cfg, n, client=client, yes=args.yes, skip_state=args.skip_state,
        state_only=args.state_only, confirm=confirm, search=search,
    )
    print(f"Đã chốt chương {n}: {res.chapter_path}")
    print(f"Đã áp {len(res.applied)} patch.")
    if res.rejected:
        print("Chưa áp (đã ghi vào state-pending): " + ", ".join(res.rejected))
    warning = pending_warning(cfg.cache_dir)
    if warning:
        print(f"Cảnh báo: {warning}")
    return 0


def _cmd_beats(root: Path, args: argparse.Namespace) -> int:
    cfg = load_config(root)
    story = _story(cfg)
    n = args.chapter
    client = LLMClient(cfg, runlog=RunLog(cfg.cache_dir, f"beats-ch{n:03d}"))
    streaming = cfg.models["writer"].stream
    stream_out = (lambda d: print(d, end="", flush=True)) if streaming else None
    path = suggest_beats(story, cfg, n, client=client, arc=args.arc, stream_out=stream_out)
    if streaming:
        print()
    print(f"Đã ghi beat: {path}")
    return 0


def _cmd_search(root: Path, args: argparse.Namespace) -> int:
    cfg = load_config(root)
    story = _story(cfg)
    idx = _search(cfg)
    idx.ensure(story)
    hits = idx.search(
        args.query, limit=args.limit, scope="all" if args.all else "canon"
    )
    if not hits:
        print("Không tìm thấy.")
    else:
        for i, hit in enumerate(hits, 1):
            suffix = f"#{hit.chunk.heading}" if hit.chunk.heading else ""
            print(f"{i}. [{hit.score:.3f}] {hit.chunk.path}{suffix}")
    if idx.last_warning:
        print(f"Cảnh báo: {idx.last_warning}")
    return 0


def _cmd_serve(root: Path, args: argparse.Namespace) -> int:
    try:
        import uvicorn

        from .server.app import create_app
        from .server.runtime import write_runtime
    except ImportError:
        print('Thiếu fastapi/uvicorn. Cài bằng: pip install -e ".[server]"')
        return 1
    library = Path(args.library).expanduser()
    home = Path(args.home).expanduser() if args.home else None
    token = args.token or secrets.token_urlsafe(32)
    library.mkdir(parents=True, exist_ok=True)
    rt = write_runtime(port=args.port, token=token, library=library, home=home)
    print(f"Server chạy tại http://127.0.0.1:{args.port} — token: {token}")
    print(f"Runtime: {rt}")
    app = create_app(library=library, token=token, home=home)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")
    return 0


_COMMANDS = {
    "init": _cmd_init,
    "doctor": _cmd_doctor,
    "index": _cmd_index,
    "context": _cmd_context,
    "write": _cmd_write,
    "check": _cmd_check,
    "rewrite": _cmd_rewrite,
    "finalize": _cmd_finalize,
    "beats": _cmd_beats,
    "search": _cmd_search,
    "serve": _cmd_serve,
}


def _force_utf8_stdio() -> None:
    """Trên Windows, stdout/stderr khi bị chuyển hướng có thể mang code page không mã hoá được tiếng Việt."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    args = build_parser().parse_args(argv)
    root = Path(args.root).resolve() if args.root else Path.cwd()
    load_dotenv(root)
    handler = _COMMANDS[args.command]
    try:
        return handler(root, args)
    except StateProposalError as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        print(f"Phản hồi thô của model:\n{exc.raw}", file=sys.stderr)
        print("Gợi ý: chưa có file nào bị ghi; hãy sửa tay hoặc thử lại lệnh.", file=sys.stderr)
        return 1
    except HarnessError as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"Lỗi: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
