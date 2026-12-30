"""站点管理：增删改、配置片段生成、多版本 fastcgi 端口。"""

from __future__ import annotations

import json

import pytest

from core.site_manager import SiteManager


@pytest.fixture()
def mgr(sandbox):
    return SiteManager()


def test_add_creates_meta_and_conf(mgr, tmp_path):
    root = tmp_path / "www"
    site = mgr.add("s1", "a.local", 8080, str(root), "8.3.36")
    assert site["php"] == "8.3.36"
    assert (mgr.sites_dir / "s1" / "site.json").exists()
    assert mgr.conf_path("s1").exists()
    assert (root / "index.php").exists()


def test_add_rejects_duplicate_name(mgr, tmp_path):
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    with pytest.raises(FileExistsError):
        mgr.add("s1", "b.local", 8081, str(tmp_path / "w2"), "8.3.36")


def test_add_allows_same_port_different_host(mgr, tmp_path):
    """同一端口放不同域名是合法的：nginx 按 Host 头分发虚拟主机。"""
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    site = mgr.add("s2", "b.local", 8080, str(tmp_path / "w2"), "8.3.36")
    assert site["port"] == 8080
    assert len(mgr.list_sites()) == 2


def test_add_rejects_same_port_same_host(mgr, tmp_path):
    """同端口 + 同域名才冲突（后者会被 nginx 忽略）。"""
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    with pytest.raises(ValueError):
        mgr.add("s2", "a.local", 8080, str(tmp_path / "w2"), "8.3.36")


def test_add_rejects_bad_name(mgr, tmp_path):
    with pytest.raises(ValueError):
        mgr.add("bad/name", "a.local", 8080, str(tmp_path / "w"), "8.3.36")


def test_update_changes_meta(mgr, tmp_path):
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    site = mgr.update("s1", php_version="8.4.27", port=8081)
    assert site["php"] == "8.4.27"
    assert site["port"] == 8081
    assert json.loads((mgr.sites_dir / "s1" / "site.json").read_text(encoding="utf-8"))["php"] == "8.4.27"


def test_update_missing_site_raises(mgr):
    with pytest.raises(FileNotFoundError):
        mgr.update("nope", host="x")


def test_remove_deletes_site(mgr, tmp_path):
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    mgr.remove("s1")
    assert not (mgr.sites_dir / "s1").exists()
    assert mgr.list_sites() == []


def test_server_block_uses_version_port(mgr, tmp_path):
    site = mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.4.27")
    block = mgr.server_block(site)
    assert "fastcgi_pass 127.0.0.1:32904;" in block
    assert "listen 8080;" in block
    assert "server_name a.local;" in block


def test_two_versions_two_ports(mgr, tmp_path):
    s1 = mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    s2 = mgr.add("s2", "b.local", 8081, str(tmp_path / "w2"), "8.4.27")
    p1 = mgr.server_block(s1)
    p2 = mgr.server_block(s2)
    assert "32903" in p1 and "32904" in p2
    assert "32903" not in p2 and "32904" not in p1


def test_same_version_sites_share_port(mgr, tmp_path):
    s1 = mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    s2 = mgr.add("s2", "b.local", 8081, str(tmp_path / "w2"), "8.3.36")
    assert "32903" in mgr.server_block(s1)
    assert "32903" in mgr.server_block(s2)


def test_write_nginx_conf_includes_each_site(mgr, tmp_path):
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    mgr.add("s2", "b.local", 8081, str(tmp_path / "w2"), "8.4.27")
    text = mgr.write_nginx_conf().read_text(encoding="utf-8")
    assert mgr.conf_path("s1").as_posix() in text
    assert mgr.conf_path("s2").as_posix() in text


def test_write_nginx_conf_raises_server_names_hash_for_long_domain(mgr, tmp_path):
    """超长域名（>32 字节）必须补 server_names_hash_bucket_size，否则 nginx 起不来。"""
    mgr.add("s1", "shopv5jkg2zb.shop.buya.hq.local", 8080, str(tmp_path / "w1"), "8.3.36")
    text = mgr.write_nginx_conf().read_text(encoding="utf-8")
    assert "server_names_hash_bucket_size 64;" in text


def test_write_nginx_conf_omits_hash_bucket_for_short_domains(mgr, tmp_path):
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    text = mgr.write_nginx_conf().read_text(encoding="utf-8")
    assert "server_names_hash_bucket_size" not in text


def test_hash_bucket_counts_long_alias_in_site_conf(mgr, tmp_path):
    """site.conf 里的 server_name 别名比 site.json 的 host 长时，也要按别名算桶大小。

    真实案例：xtx-fenzhan 的 host 是 23 字节的 ua.fenzhan...，site.conf 里另有
    29 字节的 qianxihe.fenzhan...；只看 host 会漏掉更长的别名。
    """
    mgr.add("xtx", "ua.fenzhan.xtx.hq.local", 8080, str(tmp_path / "w1"), "8.3.36")
    conf = mgr.read_conf("xtx").replace(
        "server_name ua.fenzhan.xtx.hq.local;",
        "server_name ua.fenzhan.xtx.hq.local qianxihe.fenzhan.xtx.hq.local;",
    )
    mgr.write_conf("xtx", conf)
    text = mgr.write_nginx_conf().read_text(encoding="utf-8")
    assert "server_names_hash_bucket_size 64;" in text


def test_hash_bucket_ignores_short_host_even_with_long_alias(mgr, tmp_path):
    """host ≤16 字节但 site.conf 里有长别名时，同样要补 server_names_hash_bucket_size。"""
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    assert "server_names_hash_bucket_size" not in mgr.write_nginx_conf().read_text(encoding="utf-8")
    mgr.write_conf(
        "s1",
        mgr.read_conf("s1").replace("server_name a.local;", "server_name a.local long-alias.shop.buya.hq.local;"),
    )
    text = mgr.write_nginx_conf().read_text(encoding="utf-8")
    assert "server_names_hash_bucket_size 64;" in text


def test_hash_bucket_scales_for_very_long_alias_and_ignores_comments(mgr, tmp_path):
    """超过 64 字节的别名升级到 128；注释掉的 server_name 不参与计算。"""
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    base = mgr.read_conf("s1")
    # 只在注释里出现长名字：不应触发桶设置
    mgr.write_conf("s1", base.replace("server_name a.local;", "server_name a.local;\n    # server_name " + "x" * 70 + ";"))
    assert "server_names_hash_bucket_size" not in mgr.write_nginx_conf().read_text(encoding="utf-8")
    # 真正生效的 70 字节别名：桶大小升到 128
    mgr.write_conf("s1", base.replace("server_name a.local;", f"server_name a.local {'y' * 70}.local;"))
    text = mgr.write_nginx_conf().read_text(encoding="utf-8")
    assert "server_names_hash_bucket_size 128;" in text


def test_next_port_skips_used(mgr, tmp_path):
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    assert mgr.next_port() == 8081


def test_next_free_port_only_counts_same_host(mgr, tmp_path):
    """别的域名占了 80 也不影响本域名用 80。"""
    mgr.add("s1", "a.local", 80, str(tmp_path / "w1"), "8.3.36")
    assert mgr.next_free_port(80, "b.local") == 80
    assert mgr.next_free_port(80, "a.local") == 81


def test_update_allows_same_port_different_host(mgr, tmp_path):
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    site = mgr.update("s1", host="b.local")
    assert site["port"] == 8080
    assert site["host"] == "b.local"


def test_update_rejects_same_port_same_host(mgr, tmp_path):
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    mgr.add("s2", "b.local", 8081, str(tmp_path / "w2"), "8.3.36")
    with pytest.raises(ValueError):
        mgr.update("s2", host="a.local", port=8080)


def test_update_port_conflict_checked_with_new_host(mgr, tmp_path):
    """改端口时按新域名判断冲突。"""
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    mgr.add("s2", "b.local", 8080, str(tmp_path / "w2"), "8.3.36")
    # s2 改成 a.local + 8080 -> 冲突
    with pytest.raises(ValueError):
        mgr.update("s2", host="a.local")
    # s2 改成 a.local + 8081 -> 不冲突
    site = mgr.update("s2", host="a.local", port=8081)
    assert site["host"] == "a.local"


def test_hand_written_conf_survives_regeneration(mgr, tmp_path):
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    text = mgr.read_conf("s1").replace("index index.php index.html;", "index index.php;\n    # 手写注释")
    mgr.write_conf("s1", text)
    mgr.write_nginx_conf()  # 主配置重建不应覆盖片段
    assert "# 手写注释" in mgr.read_conf("s1")


# ---------- 创建时间 / 最近使用 ----------


def _meta(mgr, name: str) -> dict:
    return json.loads((mgr.sites_dir / name / "site.json").read_text(encoding="utf-8"))


def _edit_meta(mgr, name: str, **fields) -> None:
    path = mgr.sites_dir / name / "site.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(fields)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def test_add_records_created_at(mgr, tmp_path):
    site = mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    assert len(site["created_at"]) == 19  # YYYY-MM-DD HH:MM:SS
    assert _meta(mgr, "s1")["created_at"] == site["created_at"]


def test_update_keeps_created_at(mgr, tmp_path):
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    _edit_meta(mgr, "s1", created_at="2026-01-02 03:04:05")
    mgr.update("s1", php_version="8.4.27")
    assert _meta(mgr, "s1")["created_at"] == "2026-01-02 03:04:05"


def test_legacy_site_without_created_at_gets_file_time(mgr, tmp_path):
    """旧版 site.json 没有 created_at：按元数据文件时间兜底，不报错。"""
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    path = mgr.sites_dir / "s1" / "site.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("created_at")
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    site = mgr.list_sites()[0]
    assert len(site["created_at"]) == 19


def test_touch_records_last_used_at(mgr, tmp_path):
    mgr.add("s1", "a.local", 8080, str(tmp_path / "w1"), "8.3.36")
    assert not mgr.get("s1").get("last_used_at")
    site = mgr.touch("s1", when="2026-12-30 10:20:30")
    assert site["last_used_at"] == "2026-12-30 10:20:30"
    assert _meta(mgr, "s1")["last_used_at"] == "2026-12-30 10:20:30"
    assert mgr.touch("missing") is None


def test_recent_sites_orders_by_last_used_then_created(mgr, tmp_path):
    for i, name in enumerate(("s1", "s2", "s3", "s4"), start=1):
        mgr.add(name, f"{name}.local", 8080 + i, str(tmp_path / f"w{i}"), "8.3.36")
        _edit_meta(mgr, name, created_at=f"2026-01-0{i} 09:00:00")
    mgr.touch("s1", when="2026-12-29 10:00:00")
    mgr.touch("s3", when="2026-12-30 12:00:00")
    # 用过的按最近使用倒序，没用过的按创建时间倒序兜底
    assert [s["name"] for s in mgr.recent_sites()] == ["s3", "s1", "s4", "s2"]
    assert [s["name"] for s in mgr.recent_sites(3)] == ["s3", "s1", "s4"]
