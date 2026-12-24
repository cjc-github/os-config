"""Pydantic 模型：部署 JSON 的数据契约。"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = 1
VALID_BACKENDS = {"apt", "npm", "snap", "winget", "builtin"}
WIN_BACKENDS = {"winget", "builtin", "npm"}
TOOL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
ACTION_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")
_BAD_CHARS = ("\x00", "\x1f", "\n", "\r")


def _clean(value, what: str) -> None:
    if isinstance(value, str):
        for ch in _BAD_CHARS:
            if ch in value:
                raise ValueError(f"{what} 不能包含控制字符 {ch!r}")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _clean(item, f"{what}[{i}]")


class ToolSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    type: Literal["package", "config"]
    backend: str = ""
    packages: str = ""
    version: str = ""
    commands: str = ""
    track: Literal["latest", "pin"] = "latest"
    deps: list[str] = Field(default_factory=list)
    desc: str = ""
    group: str = "misc"
    action: str = ""
    artifacts: list[str] = Field(default_factory=list)
    sudo: bool = False
    platforms: list[str] = Field(default_factory=lambda: ["linux"])
    win_backend: str = ""
    win_packages: str = ""
    win_commands: str = ""
    win_version: str = ""
    win_artifacts: list[str] = Field(default_factory=list)
    win_deps: list[str] = Field(default_factory=list)
    win_action: str = ""

    @field_validator("deps", "artifacts", "platforms", "win_artifacts", "win_deps")
    @classmethod
    def _nonempty_list_items(cls, value: list[str], info):
        for item in value:
            if not isinstance(item, str) or item == "":
                raise ValueError(f"{info.field_name} 必须是非空字符串数组")
        return value

    @field_validator("platforms")
    @classmethod
    def _valid_platforms(cls, value: list[str]):
        for p in value:
            if p not in ("linux", "win"):
                raise ValueError(f"platforms 非法：{p}（应为 linux/win）")
        if len(set(value)) != len(value):
            raise ValueError("platforms 含重复值")
        return value

    @model_validator(mode="after")
    def _validate_consistency(self):
        for name in self.model_fields:
            _clean(getattr(self, name), name)
        if self.type == "package":
            if self.backend not in VALID_BACKENDS:
                raise ValueError(f"backend 非法：{self.backend or '<空>'}（应为 apt/npm/snap/winget/builtin）")
            if not self.packages:
                raise ValueError("缺少 packages")
        elif self.type == "config":
            if not self.action:
                raise ValueError("缺少 action")
            if not ACTION_RE.fullmatch(self.action):
                raise ValueError(f"action 非法：{self.action}（仅允许小写字母、数字、_、-）")
        if self.track == "pin" and not self.version:
            raise ValueError("track=pin 但缺少 version")
        if self.win_backend and self.win_backend not in WIN_BACKENDS:
            raise ValueError(f"win_backend 非法：{self.win_backend}（应为 winget/builtin/npm）")
        if self.win_action and not ACTION_RE.fullmatch(self.win_action):
            raise ValueError(f"win_action 非法：{self.win_action}（仅允许小写字母、数字、_、-）")
        if self.type == "package" and "win" in self.platforms:
            eff = self.win_backend or self.backend
            if eff not in WIN_BACKENDS:
                raise ValueError(f"platforms 含 win 且有效 backend={eff or '<空>'}，缺少 win_backend")
            if eff == "winget":
                if self.win_backend != "winget":
                    raise ValueError("platforms 含 win 且有效 backend=winget，缺少 win_backend")
                if not self.win_packages:
                    raise ValueError("声明了 win_backend=winget 但缺少 win_packages")
            elif eff == "builtin" and self.win_backend != "builtin":
                raise ValueError("platforms 含 win 且有效 backend=builtin，缺少 win_backend=builtin")
        return self


class DeploymentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str
    desc: str = ""
    extends: str = ""
    tools: list[str] = Field(default_factory=list)
    params: dict[str, str] = Field(default_factory=dict)
    source: str = ""

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        if not NAME_RE.fullmatch(value):
            raise ValueError(f"profile 名称非法：{value!r}")
        return value

    @model_validator(mode="after")
    def _validate_consistency(self):
        for name in ("desc", "extends", "source"):
            _clean(getattr(self, name), name)
        _clean(self.tools, "tools")
        if any(not isinstance(t, str) or not t for t in self.tools):
            raise ValueError("tools 必须是非空字符串数组")
        for k, v in self.params.items():
            _clean(k, "params key")
            _clean(v, "params value")
        return self


def validate_dataset(tools: list[tuple[str, ToolSpec]], deployments: list[DeploymentSpec]) -> None:
    by_id: dict[str, ToolSpec] = {}
    for tid, spec in tools:
        if not TOOL_ID_RE.fullmatch(tid):
            raise ValueError(f"catalog 非法工具标识：{tid!r}")
        if tid in by_id:
            raise ValueError(f"catalog 工具重复定义：{tid}")
        by_id[tid] = spec
    for tid, spec in tools:
        for dep in spec.deps:
            if dep not in by_id:
                raise ValueError(f"catalog [{tid}] 依赖未定义的工具：{dep}")
        for dep in spec.win_deps:
            if dep not in by_id:
                raise ValueError(f"catalog [{tid}] win_deps 依赖未定义的工具：{dep}")
    seen: set[str] = set()
    for dep in deployments:
        if dep.name in seen:
            raise ValueError(f"profile 重名：{dep.name}")
        seen.add(dep.name)
