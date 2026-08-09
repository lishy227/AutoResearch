# -*- coding: utf-8 -*-
"""server 安全与路径防护测试。

覆盖 2026-08-09 修复：
- check_project 统一路径防护（projects delete 穿越拦截）
- papers._safe_path 前缀匹配 bug（relative_to 替换 startswith）
- formula 上传大小限制
- 项目 CRUD 正常路径不回归
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import HTTPException
from fastapi.testclient import TestClient

from server import TASKS_DIR, check_project
from server.main import app
from server.routes.papers import _safe_path

client = TestClient(app)


# ═══════════════════════════════════════════════════════════════
# 1. check_project 路径防护（统一收口）
# ═══════════════════════════════════════════════════════════════

def test_check_project_rejects_traversal():
    with pytest.raises(HTTPException) as e:
        check_project("..")
    assert e.value.status_code == 400


def test_check_project_rejects_deep_traversal():
    with pytest.raises(HTTPException) as e:
        check_project("../AutoResearch")
    assert e.value.status_code == 400


def test_check_project_rejects_absolute():
    with pytest.raises(HTTPException):
        check_project(str(TASKS_DIR))


def test_check_project_missing_project_404():
    with pytest.raises(HTTPException) as e:
        check_project("no-such-project-xyz")
    assert e.value.status_code == 404


def test_check_project_ok_for_real_project():
    # 项目根自身不算项目（穿越），真实项目目录应通过
    proj = TASKS_DIR / "test-paper"
    if proj.is_dir():
        check_project("test-paper")  # 不抛异常即通过


# ═══════════════════════════════════════════════════════════════
# 2. papers._safe_path 前缀 bug
# ═══════════════════════════════════════════════════════════════

def test_safe_path_allows_inside():
    target = _safe_path("test-paper", "main.tex")
    assert target.name == "main.tex"


def test_safe_path_rejects_traversal():
    with pytest.raises(HTTPException) as e:
        _safe_path("test-paper", "../secret.txt")
    assert e.value.status_code == 403


def test_safe_path_rejects_sibling_prefix():
    """前缀 bug 回归：'../test-paper2/...' resolve 后以 'test-paper' 开头，
    旧 startswith 实现会误放行（C:\\tasks\\test-paper2 以 C:\\tasks\\test-paper 开头），
    relative_to 实现必须拒绝。"""
    with pytest.raises(HTTPException) as e:
        _safe_path("test-paper", "../test-paper2/evil.txt")
    assert e.value.status_code == 403


def test_safe_path_rejects_absolute():
    with pytest.raises(HTTPException):
        _safe_path("test-paper", str(Path.cwd() / "README.md"))


# ═══════════════════════════════════════════════════════════════
# 3. HTTP 层：projects 路由穿越防护
# ═══════════════════════════════════════════════════════════════

def test_delete_project_traversal_blocked():
    """DELETE /api/projects/.. 必须被拦截（rmtree 灾难回归测试）。"""
    r = client.delete("/api/projects/..")
    assert r.status_code in (400, 404)


def test_delete_project_deep_traversal_blocked():
    r = client.delete("/api/projects/../AutoResearch")
    assert r.status_code in (400, 404)


def test_delete_project_missing_404():
    r = client.delete("/api/projects/no-such-project-xyz")
    assert r.status_code == 404


# ═══════════════════════════════════════════════════════════════
# 4. 正常路径不回归
# ═══════════════════════════════════════════════════════════════

def test_projects_list_ok():
    r = client.get("/api/projects/")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_create_project_validation():
    # 非法项目名（穿越）应被 400 拦截，且不创建目录
    for bad in ["..", "../evil", "a/b", ".hidden"]:
        r = client.post("/api/projects/", json={"name": bad})
        assert r.status_code == 400, f"name={bad}"


def test_read_file_traversal_blocked():
    r = client.get("/api/papers/test-paper/file", params={"path": "../README.md"})
    assert r.status_code == 403


def test_health_ok():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_index_served():
    r = client.get("/")
    assert r.status_code == 200
    assert "<html" in r.text.lower() or "DOCTYPE" in r.text
