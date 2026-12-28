"""七动词编排器。"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..actions import ActionError, get_action
from .backends import Backends
from .graph import GraphError, build_graph
from .runtime import Runtime, RuntimeError_
from .state import StateError

SKIP = 100


@dataclass
class RunResult:
    ok: int = 0
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    order: list[str] = field(default_factory=list)
    rolled_back: bool = False

    @property
    def rc(self) -> int:
        return 1 if self.failed else 0


class Orchestrator:
    def __init__(self, rt: Runtime):
        self.rt = rt
        self.backends = Backends(rt)

    # -- helpers ------------------------------------------------------------
    def is_installed(self, tool) -> bool:
        if tool.type == "config":
            return self.rt.state.has(tool.id)
        return self.backends.is_installed(tool)

    def _needs_write_lock(self, verb: str) -> bool:
        if self.rt.options.dry_run:
            return False
        if verb in ("install", "update", "remove"):
            return True
        return verb == "verify" and self.rt.options.fix

    def _action_verb(self, verb: str) -> str:
        return {"install": "apply", "update": "apply", "remove": "remove",
                "verify": "verify", "status": "status"}[verb]

    def _dispatch_action(self, tool, averb: str) -> int:
        action_name = self.rt.effective_action(tool)
        if not action_name:
            self.rt.error(f"[{tool.id}] catalog 未声明 action")
            return 2
        try:
            module = get_action(action_name)
        except ActionError as exc:
            if averb == "status":
                print(f"    {tool.id:<22} config:{action_name}")
                return 0
            self.rt.error(f"[{tool.id}] {exc}")
            return 2
        fn = getattr(module, averb, None)
        if fn is None:
            if averb == "status":
                print(f"    {tool.id:<22} config:{action_name}")
                return 0
            self.rt.error(f"[{tool.id}] 动作 {action_name} 不支持动词 {averb}")
            return 2
        return int(fn(self.rt, tool) or 0)

    def _sync_state(self, verb: str, tool) -> None:
        if tool.type != "config":
            return
        if verb in ("install", "update"):
            arts = self.rt.artifact_paths(tool)
            self.rt.state.record(tool.id, self.rt.effective_action(tool), arts)
        elif verb == "remove":
            self.rt.state.forget(tool.id)

    def _is_write_verb(self, verb: str) -> bool:
        return verb in ("install", "update", "remove")

    def _warn_dependents(self, order: list[str]) -> None:
        oset = set(order)
        for tid in order:
            deps = [o for o in order if tid in self.rt.tool_deps(self.rt.tools[o])]
            if deps:
                self.rt.warn(f"[{tid}] 被以下项依赖，它们将先于本项删除：{' '.join(deps)}")
        external = []
        for dent in self.rt.tool_order:
            if dent in oset:
                continue
            if any(dep in oset for dep in self.rt.tool_deps(self.rt.tools[dent])) and self.is_installed(self.rt.tools[dent]):
                external.append(dent)
        if external:
            self.rt.warn(f"以下已安装的工具依赖本次卸载的项，卸载后可能失效：{' '.join(external)}")
            self.rt.warn("如需一并卸载，请把它们一起加入本次选择。")

    # -- one item -----------------------------------------------------------
    def _dispatch(self, verb: str, tool) -> int:
        if not self.rt.platform_ok(tool):
            self.rt.info(f"[{tool.id}] 不适用于当前平台（platforms={' '.join(tool.platforms)}），跳过")
            return SKIP
        if self.rt.options.no_sudo and self.rt.needs_sudo(tool):
            self.rt.warn(f"[{tool.id}] 需要提权，--no-sudo 下跳过")
            return SKIP
        if self.rt.options.dry_run and self._is_write_verb(verb):
            self.rt.info(f"[{tool.id}] [dry-run] 将执行 {verb}（type={tool.type}）")
            return 0
        if tool.type == "package":
            return self.backends.dispatch(verb, tool)
        rc = self._dispatch_action(tool, self._action_verb(verb))
        if rc == 0:
            self._sync_state(verb, tool)
        return rc

    def _verify_or_fix(self, tool) -> int:
        rc = self._dispatch("verify", tool)
        if rc in (0, SKIP):
            return rc
        if not self.rt.options.fix or self.rt.options.dry_run:
            return rc
        self.rt.warn(f"[{tool.id}] 校验未通过（rc={rc}），执行 apply 修复")
        if self._dispatch("install", tool) != 0:
            self.rt.error(f"[{tool.id}] 修复失败")
            return 1
        if self._dispatch("verify", tool) != 0:
            self.rt.error(f"[{tool.id}] 修复后复验仍未通过")
            return 1
        self.rt.ok(f"[{tool.id}] 已修复并通过复验")
        return 0

    def _run_one(self, verb: str, tool) -> int:
        if verb == "verify" and self.rt.options.fix:
            return self._verify_or_fix(tool)
        return self._dispatch(verb, tool)

    # -- main ---------------------------------------------------------------
    def run(self, verb: str, selected: list[str]) -> RunResult:
        if verb not in ("install", "update", "remove", "verify", "status"):
            self.rt.error(f"未知动词：{verb}（应为 install/update/remove/verify/status）")
            return RunResult(failed=["<verb>"])
        if not selected:
            self.rt.error("未选择任何工具")
            return RunResult(failed=["<selection>"])
        deps_map = {tid: self.rt.tool_deps(self.rt.tools[tid]) for tid in self.rt.tool_order}
        try:
            order = build_graph(selected, lambda tid: deps_map.get(tid, []))
        except GraphError as exc:
            self.rt.error(str(exc))
            return RunResult(failed=["<graph>"])
        if verb == "remove":
            order.reverse()
            self._warn_dependents(order)

        result = RunResult(order=list(order))
        need_lock = self._needs_write_lock(verb)
        if need_lock:
            try:
                self.rt.state.acquire_lock()
                self.rt.state.snapshot()
            except StateError as exc:
                self.rt.error(str(exc))
                return RunResult(failed=["<lock>"])
        self.rt.events.emit("run_start", verb=verb, phase=verb,
                            dry_run=self.rt.options.dry_run, ids=order)
        self.rt.log.section(f"{verb}：共 {len(order)} 项（含依赖闭包）")
        failed = False
        try:
            for idx, tid in enumerate(order):
                tool = self.rt.tools[tid]
                self.rt.info(f"[{tid}] {tool.desc or tid}（type={tool.type}{'/' + self.rt.effective_backend(tool) if tool.type == 'package' else ''}）")
                self.rt.events.emit("item_start", id=tid, verb=verb, phase=verb, type=tool.type)
                rc = self._run_one(verb, tool)
                if rc == 0:
                    status = "planned" if (self.rt.options.dry_run and self._is_write_verb(verb)) else "ok"
                elif rc == SKIP:
                    status = "skipped"
                else:
                    status = "failed"
                self.rt.events.emit("item_end", id=tid, verb=verb, phase=verb, type=tool.type,
                                    status=status, rc=rc)
                if status in ("ok", "planned"):
                    result.ok += 1
                elif status == "skipped":
                    result.skipped.append(tid)
                else:
                    result.failed.append(tid)
                    self.rt.error(f"[{tid}] {verb} 失败（rc={rc}）")
                    failed = True
                    if not self.rt.options.keep_going:
                        break
                    self.rt.warn("继续执行其余工具（--keep-going）")
        finally:
            if failed and need_lock and not self.rt.options.keep_going:
                restored = [str(e.path) for e in self.rt.rollback.entries]
                self.rt.rollback.rollback()
                self.rt.state.restore_snapshot()
                result.rolled_back = True
                self.rt.events.emit("rollback", phase=verb, restored=restored)
            elif need_lock:
                self.rt.rollback.cleanup_tmpfiles()
                self.rt.state.discard_snapshot()
            if need_lock:
                self.rt.state.release_lock()

        self.rt.log.section(f"{verb} 汇总：成功 {result.ok} / 跳过 {len(result.skipped)} / 失败 {len(result.failed)}")
        if result.skipped:
            self.rt.warn(f"跳过：{' '.join(result.skipped)}")
        if result.failed:
            self.rt.error(f"失败：{' '.join(result.failed)}")
            if self.rt.options.keep_going:
                self.rt.warn("--keep-going：已跑完其余工具，保留成功项，不触发整体回滚")
        self.rt.events.emit("run_end", verb=verb, phase=verb, ok=result.ok,
                            skipped=len(result.skipped), failed=len(result.failed),
                            rc=result.rc, rolled_back=result.rolled_back)
        return result
