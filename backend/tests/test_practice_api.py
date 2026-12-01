"""同步练习抽题测试：配额、确定性、缺口、知识点上限。"""

from __future__ import annotations

from conftest import KP_CIRCULATION, KP_CLIMATE, KP_HEATING, SECTION_HEATING


def _seed(client, make_question) -> None:
    specs = [
        (1, KP_HEATING, "晴朗夜晚气温低的原因（  ）"),
        (2, KP_HEATING, "近地面大气直接热源（  ）"),
        (2, KP_HEATING, "温室大棚保温原理（  ）"),
        (3, KP_HEATING, "大气逆辐射的日变化（  ）"),
        (2, KP_CIRCULATION, "海陆风的形成（  ）"),
        (4, KP_CIRCULATION, "城市热岛环流方向（  ）"),
        (5, KP_CLIMATE, "温带海洋性气候的成因（  ）"),
    ]
    for difficulty, knowledge, content in specs:
        make_question(
            publish=True,
            content=content,
            difficulty=difficulty,
            knowledge_points=[knowledge],
            options=[
                {"label": "A", "content": "选项甲"},
                {"label": "B", "content": "选项乙"},
                {"label": "C", "content": "选项丙"},
            ],
            answer="A",
        )


def test_availability_counts(client, make_question) -> None:
    _seed(client, make_question)
    data = client.get(f"/api/practice/availability?section_code={SECTION_HEATING}").json()
    assert data["matched"] == 6, "heating 4 题 + circulation 2 题"
    assert data["by_difficulty"] == {"1": 1, "2": 3, "3": 1, "4": 1, "5": 0}
    assert data["published_total"] == 7


def test_generate_respects_quota(client, make_question) -> None:
    _seed(client, make_question)
    response = client.post(
        "/api/practice/generate",
        json={
            "section_code": SECTION_HEATING,
            "count": 4,
            "difficulty_quota": {"1": 1, "2": 2, "3": 1},
            "seed": "quota",
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["stats"]["by_difficulty"] == {"1": 1, "2": 2, "3": 1, "4": 0, "5": 0}
    assert data["warnings"] == []
    difficulties = sorted(question["difficulty"] for question in data["questions"])
    assert difficulties == [1, 2, 2, 3]


def test_generate_is_deterministic(client, make_question) -> None:
    _seed(client, make_question)
    body = {"section_code": SECTION_HEATING, "count": 3, "seed": "same"}
    first = client.post("/api/practice/generate", json=body).json()
    second = client.post("/api/practice/generate", json=body).json()
    assert [item["id"] for item in first["questions"]] == [item["id"] for item in second["questions"]]


def test_shortfall_is_reported(client, make_question) -> None:
    _seed(client, make_question)
    data = client.post(
        "/api/practice/generate",
        json={"section_code": SECTION_HEATING, "count": 5, "difficulty_quota": {"5": 3, "4": 2}},
    ).json()
    assert data["stats"]["shortfall"] == {"5": 3, "4": 1}
    assert any("难度5缺3" in warning for warning in data["warnings"])


def test_knowledge_mode_matches_children(client, make_question) -> None:
    _seed(client, make_question)
    data = client.post(
        "/api/practice/generate",
        json={"knowledge_codes": ["nature.atmos"], "count": 6, "seed": "parent"},
    ).json()
    assert data["stats"]["candidates"] == 7, "nature.atmos 下 4 道受热 + 2 道环流 + 1 道气候"
    assert data["title"].startswith("知识点专项")


def test_unknown_section_returns_404(client) -> None:
    assert client.get("/api/practice/availability?section_code=nope").status_code == 404


def test_empty_result_has_warning(client) -> None:
    data = client.post("/api/practice/generate", json={"section_code": SECTION_HEATING, "count": 3}).json()
    assert data["questions"] == []
    assert any("没有与该节" in warning for warning in data["warnings"])


def test_max_per_code(client, make_question) -> None:
    for index in range(3):
        make_question(
            publish=True,
            content=f"同一知识点第 {index} 题（  ）",
            difficulty=2,
            knowledge_points=[KP_HEATING],
            options=[{"label": "A", "content": "甲"}, {"label": "B", "content": "乙"}],
            answer="A",
        )
    make_question(
        publish=True,
        content="另一知识点题（  ）",
        difficulty=2,
        knowledge_points=[KP_CIRCULATION],
        options=[{"label": "A", "content": "甲"}, {"label": "B", "content": "乙"}],
        answer="A",
    )
    data = client.post(
        "/api/practice/generate",
        json={
            "section_code": SECTION_HEATING,
            "count": 2,
            "difficulty_quota": {"2": 2},
            "max_per_code": 1,
            "seed": "cap",
        },
    ).json()
    assert len(data["questions"]) == 2
    codes = [code for question in data["questions"] for code in question["knowledge_codes"]]
    assert len(codes) == len(set(codes)), "max_per_code=1 时不同知识点才允许各出一题"


def test_type_quota_and_region_year(client, make_question) -> None:
    options = [{"label": "A", "content": "甲"}, {"label": "B", "content": "乙"}]
    make_question(
        publish=True,
        content="江苏2025单选（  ）",
        knowledge_points=[KP_HEATING],
        options=options,
        answer="A",
        region="江苏",
        year=2025,
    )
    make_question(
        publish=True,
        content="北京2020综合（  ）",
        question_type="综合题",
        knowledge_points=[KP_HEATING],
        answer="简答",
        region="北京",
        year=2020,
    )
    availability = client.get(
        f"/api/practice/availability?section_code={SECTION_HEATING}&regions=江苏&year_from=2023"
    ).json()
    assert availability["by_type"] == {"单项选择": 1, "综合题": 1}
    assert availability["by_region"] == {"江苏": 1, "北京": 1}
    assert availability["preferred"] == 1

    data = client.post(
        "/api/practice/generate",
        json={
            "section_code": SECTION_HEATING,
            "count": 2,
            "question_type_quota": {"单项选择": 1, "综合题": 1},
            "regions": ["江苏"],
            "year_from": 2023,
            "seed": "region",
        },
    ).json()
    assert data["stats"]["by_type"] == {"单项选择": 1, "综合题": 1}
    assert data["filters"]["regions"] == ["江苏"]
    assert data["filters"]["year_from"] == 2023

    preferred = client.post(
        "/api/practice/generate",
        json={"section_code": SECTION_HEATING, "count": 1, "regions": ["江苏"], "year_from": 2023},
    ).json()
    assert preferred["questions"][0]["content"] == "江苏2025单选（  ）"
