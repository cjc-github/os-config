"""os-config 命令行入口（Click）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click

from .db import build_database, ensure_database, load_sources
from .engine.doctor import doctor_run
from .engine.export import export_run
from .engine.orchestrator import Orchestrator
from .engine.runtime import Runtime, RuntimeError_, RuntimeOptions
from .paths import Paths

VERBS = ("install", "update", "remove", "verify", "status", "export", "doctor", "bootstrap")


def _catalog_list(rt: Runtime) -> list[dict]:
    out = []
    for tid in rt.tool_order:
        t = rt.tools[tid]
        out.append({
            "id": tid,
            "group": t.group,
            "type": t.type,
            "backend": t.backend,
            "packages": t.packages,
            "version": t.version,
            "track": t.track,
            "commands": t.commands,
            "deps": " ".join(t.deps),
            "desc": t.desc,
            "action": t.action,
            "artifacts": rt.artifact_paths(t),
            "platforms": " ".join(t.platforms),
            "sudo": bool(t.sudo),
        })
    return out


def _profiles_list(rt: Runtime) -> list[dict]:
    out = []
    for name in rt.deployment_order:
        dep = rt.deployments[name]
        raw_tools = list(dep.tools)
        tokens: list[str] = []
        tools: list[str] = []
        error = ""
        try:
            tokens = rt.deployment_tokens(name)
            tools = rt.resolve_deployment(name)
        except RuntimeError_ as exc:
            error = str(exc)
        out.append({
            "name": name,
            "desc": dep.desc,
            "extends": dep.extends,
            "raw_tools": raw_tools,
            "tokens": tokens,
            "tools": tools,
            "error": error,
        })
    return out


def _list_json(rt: Runtime) -> None:
    click.echo(json.dumps({"catalog": _catalog_list(rt), "profiles": _profiles_list(rt)},
                          ensure_ascii=False))


def _list_human(rt: Runtime) -> None:
    click.echo("")
    click.echo("工具目录（backend/os_config/deployments/*.json）")
    click.echo(f"  {'ID':<14} {'GROUP':<10} {'TYPE':<22} {'DEPS':<16} DESC")
    for tid in rt.tool_order:
        t = rt.tools[tid]
        typ = t.type if t.type != "package" else f"package/{rt.effective_backend(t)}"
        click.echo(f"  {tid:<14} {t.group:<10} {typ:<22} {' '.join(t.deps) or '-':<16} {t.desc or '-'}")
    if rt.deployment_order:
        click.echo("")
        click.echo("部署清单（backend/os_config/deployments/*.json）")
        click.echo(f"  {'NAME':<14} DESC")
        for name in rt.deployment_order:
            click.echo(f"  {name:<14} {rt.deployments[name].desc or '-'}")
    click.echo("")
    click.echo("用法：os-config [install|update|remove|verify|status|export|doctor] --profile <名字> [--dry-run]")
    click.echo("")


@click.command(context_settings={"help_option_names": ["-h", "--help"]})
@click.argument("verb", required=False, default="install")
@click.option("--profile", "profile_name", default="", help="使用部署清单")
@click.option("--pick", default="", help="临时选择，逗号分隔")
@click.option("--all", "all_tools", is_flag=True, help="选择全部工具")
@click.option("--list", "list_tools", is_flag=True, help="列出工具与部署清单")
@click.option("--json", "json_output", is_flag=True, help="与 --list 连用输出 JSON")
@click.option("--dry-run", is_flag=True, help="只打印计划")
@click.option("--force", is_flag=True, help="忽略幂等判断")
@click.option("--fix", is_flag=True, help="verify 未通过时自动修复并复验")
@click.option("--keep-going", is_flag=True, help="单项失败不中断")
@click.option("--no-sudo", is_flag=True, help="跳过需要提权的项")
@click.option("--yes", "assume_yes", is_flag=True, help="非交互确认")
@click.option("--output", "output_path", type=click.Path(path_type=Path), default=None, help="export 输出路径")
@click.option("--debug", is_flag=True, help="调试日志")
@click.pass_context
def cli(ctx: click.Context, verb: str, profile_name: str, pick: str, all_tools: bool,
        list_tools: bool, json_output: bool, dry_run: bool, force: bool, fix: bool,
        keep_going: bool, no_sudo: bool, assume_yes: bool, output_path: Path | None, debug: bool) -> None:
    """os-config —— 声明式开发环境初始化与部署工具。"""
    if verb not in VERBS:
        raise click.UsageError(f"未知动词：{verb}（应为 {'/'.join(VERBS[:7])}）")
    if fix and verb != "verify":
        raise click.UsageError("--fix 只能与 verify 一起用")
    if output_path is not None and verb != "export":
        raise click.UsageError("--output 只能与 export 一起用")
    if json_output and not list_tools:
        raise click.UsageError("--json 必须与 --list 一起使用")
    if sum([bool(all_tools), bool(pick), bool(profile_name)]) > 1:
        raise click.UsageError("--profile / --pick / --all 只能选一个")
    if dry_run and fix:
        click.secho("警告：--dry-run 下 --fix 不生效（不会做任何修复）", fg="yellow", err=True)

    paths = Paths()
    if verb == "bootstrap":
        try:
            result = build_database(paths.deployments_dir, paths.db_file)
            click.echo(f"built: {result.db_file} ({result.tools} tools, {result.deployments} deployments)")
            return
        except Exception as exc:
            click.echo(f"error: {exc}", err=True)
            sys.exit(1)

    options = RuntimeOptions(
        dry_run=dry_run, force=force, no_sudo=no_sudo, assume_yes=assume_yes,
        keep_going=keep_going, fix=fix, debug=debug,
    )
    try:
        rt = Runtime(paths=paths, options=options)
    except RuntimeError_ as exc:
        click.echo(f"error: {exc}", err=True)
        sys.exit(1)

    if list_tools:
        if json_output:
            _list_json(rt)
        else:
            _list_human(rt)
        return

    if verb in ("export", "doctor"):
        if verb == "export":
            sys.exit(export_run(rt, output_path))
        sys.exit(doctor_run(rt))

    try:
        if pick:
            selected = rt.resolve_tokens([t.strip() for t in pick.split(",")], "cli")
        elif all_tools:
            selected = list(rt.tool_order)
        elif profile_name:
            selected = rt.resolve_deployment(profile_name)
        else:
            selected = rt.resolve_deployment("default")
    except RuntimeError_ as exc:
        click.echo(f"error: {exc}", err=True)
        sys.exit(2)

    rt.log.section(f"os-config {verb}")
    rt.info(f"PROJECT_DIR = {paths.root}")
    rt.info(f"选择 = {len(selected)} 项：{' '.join(selected)}")
    if dry_run:
        rt.warn("dry-run：不做任何写操作")
    if no_sudo:
        rt.warn("no-sudo：将跳过需要提权的项")

    result = Orchestrator(rt).run(verb, selected)
    if result.failed:
        click.echo(f"error: {verb} 未全部成功", err=True)
    sys.exit(result.rc)


def main() -> None:
    cli(prog_name="os-config")


if __name__ == "__main__":
    main()
