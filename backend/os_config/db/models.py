"""SQLAlchemy 2.0 ORM 模型。"""

from __future__ import annotations

from sqlalchemy import ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class MetaRow(Base):
    __tablename__ = "meta"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)


class ToolRow(Base):
    __tablename__ = "tools"
    ord: Mapped[int] = mapped_column(Integer, nullable=False)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    type: Mapped[str] = mapped_column(String, nullable=False)
    backend: Mapped[str] = mapped_column(String, default="", nullable=False)
    packages: Mapped[str] = mapped_column(Text, default="", nullable=False)
    version: Mapped[str] = mapped_column(String, default="", nullable=False)
    commands: Mapped[str] = mapped_column(Text, default="", nullable=False)
    track: Mapped[str] = mapped_column(String, default="latest", nullable=False)
    desc: Mapped[str] = mapped_column(Text, default="", nullable=False)
    group_name: Mapped[str] = mapped_column(String, default="misc", nullable=False)
    action: Mapped[str] = mapped_column(String, default="", nullable=False)
    sudo: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    platforms: Mapped[str] = mapped_column(String, default="linux", nullable=False)
    win_backend: Mapped[str] = mapped_column(String, default="", nullable=False)
    win_packages: Mapped[str] = mapped_column(Text, default="", nullable=False)
    win_commands: Mapped[str] = mapped_column(Text, default="", nullable=False)
    win_version: Mapped[str] = mapped_column(String, default="", nullable=False)
    win_action: Mapped[str] = mapped_column(String, default="", nullable=False)


class ToolDepRow(Base):
    __tablename__ = "tool_deps"
    tool_id: Mapped[str] = mapped_column(ForeignKey("tools.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String, primary_key=True)
    ord: Mapped[int] = mapped_column(Integer, primary_key=True)
    dep: Mapped[str] = mapped_column(String, nullable=False)


class ToolArtifactRow(Base):
    __tablename__ = "tool_artifacts"
    tool_id: Mapped[str] = mapped_column(ForeignKey("tools.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String, primary_key=True)
    ord: Mapped[int] = mapped_column(Integer, primary_key=True)
    path: Mapped[str] = mapped_column(Text, nullable=False)


class DeploymentRow(Base):
    __tablename__ = "deployments"
    ord: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String, primary_key=True)
    desc: Mapped[str] = mapped_column(Text, default="", nullable=False)
    extends: Mapped[str] = mapped_column(String, default="", nullable=False)
    params: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


class DeploymentToolRow(Base):
    __tablename__ = "deployment_tools"
    __table_args__ = (UniqueConstraint("deployment", "ord"),)
    deployment: Mapped[str] = mapped_column(ForeignKey("deployments.name", ondelete="CASCADE"), primary_key=True)
    ord: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String, nullable=False)
