"""教材目录与知识点词表：加载、结构、检索。"""

from __future__ import annotations


def test_versions_and_volumes(client) -> None:
    data = client.get("/api/catalog/versions").json()
    codes = [version["code"] for version in data["versions"]]
    assert codes == ["lujiao", "renjiao"]
    volumes = sum(len(version["volumes"]) for version in data["versions"])
    assert volumes == 10


def test_volume_detail(client) -> None:
    volume = client.get("/api/catalog/volumes/renjiao-gz-bx1").json()
    assert len(volume["units"]) == 6
    sections = sum(len(unit["sections"]) for unit in volume["units"])
    assert sections == 23
    assert volume["units"][0]["name"].startswith("第一章")


def test_section_lookup_returns_volume(client) -> None:
    section = client.get("/api/catalog/sections/renjiao-gz-bx1-u2s2").json()
    assert section["volume_code"] == "renjiao-gz-bx1"
    assert section["knowledge_codes"] == ["nature.atmos.heating", "nature.atmos.circulation"]
    assert client.get("/api/catalog/sections/nope").status_code == 404


def test_knowledge_tree_and_lookup(client) -> None:
    tree = client.get("/api/knowledge/tree").json()
    assert len(tree["nodes"]) == 4
    assert tree["errors"] == []

    hits = client.get("/api/knowledge/lookup?q=大气").json()
    assert hits["total"] >= 4
    assert all("大气" in (item["name"] + item["path"]) for item in hits["items"][:3])

    leaf = client.get("/api/knowledge/lookup?q=heating").json()
    assert leaf["items"][0]["code"] == "nature.atmos.heating"
