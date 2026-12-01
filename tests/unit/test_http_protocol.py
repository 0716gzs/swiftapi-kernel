"""HTTP 协议级行为：错误路径、405/HEAD、冲突检测（评审 P1-5 / P1-8）。"""

from __future__ import annotations

import httpx
import pytest
from pydantic import BaseModel

from swiftapi.core.errors.handlers import register_exception_handlers
from swiftapi.core.http import App, Body, Query
from swiftapi.core.http.routing import RouteConflictError


class Payload(BaseModel):
    email: str


@pytest.fixture()
def app() -> App:
    instance = App(title="protocol", version="0.0.0", openapi_url="")
    register_exception_handlers(instance)

    @instance.post("/echo")
    async def echo(payload: Payload) -> dict[str, str]:
        return {"email": payload.email}

    @instance.get("/items/{item_id}")
    async def item(item_id: str, limit: int = Query(20)) -> dict[str, object]:
        return {"id": item_id, "limit": limit}

    return instance


@pytest.fixture()
async def client(app: App):
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as instance:
        yield instance


async def test_empty_body_is_422(client: httpx.AsyncClient) -> None:
    response = await client.post("/echo")
    assert response.status_code == 422
    body = response.json()
    assert body["errors"][0]["loc"] == ["body"]
    assert body["errors"][0]["type"] == "missing"


async def test_invalid_json_is_422(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/echo", content=b"{not-json", headers={"content-type": "application/json"}
    )
    assert response.status_code == 422
    assert response.json()["errors"][0]["type"] == "json_invalid"


async def test_query_type_mismatch_is_422(client: httpx.AsyncClient) -> None:
    response = await client.get("/items/42?limit=abc")
    assert response.status_code == 422
    assert response.json()["errors"][0]["loc"] == ["query", "limit"]


async def test_method_not_allowed_has_allow_header(client: httpx.AsyncClient) -> None:
    response = await client.delete("/items/42")
    assert response.status_code == 405
    assert "GET" in response.headers["allow"]


async def test_head_reuses_get_without_body(client: httpx.AsyncClient) -> None:
    get = await client.get("/items/42")
    head = await client.head("/items/42")
    assert head.status_code == 200
    assert head.content == b""
    assert head.headers["content-length"] == get.headers["content-length"]


async def test_path_param_decoded(client: httpx.AsyncClient) -> None:
    response = await client.get("/items/%E8%AE%A2%E5%8D%95")
    assert response.status_code == 200
    assert response.json()["id"] == "订单"


async def test_duplicate_route_rejected() -> None:
    app = App(title="dup", version="0", openapi_url="")

    @app.get("/same")
    async def first() -> dict[str, str]:
        return {}

    with pytest.raises(RouteConflictError) as exc:

        @app.get("/same")
        async def second() -> dict[str, str]:
            return {}

    assert "/same" in str(exc.value)


async def test_invalid_response_model_rejected_at_registration() -> None:
    app = App(title="bad-model", version="0", openapi_url="")

    with pytest.raises(TypeError) as exc:

        @app.get("/stats", response_model=dict[str, int])
        async def stats() -> dict[str, int]:
            return {"a": 1}

    assert "OutModel" in str(exc.value)


async def test_operation_ids_are_unique(app: App) -> None:
    schema = app.openapi()
    ids = [
        operation["operationId"]
        for path_item in schema["paths"].values()
        for operation in path_item.values()
    ]
    assert len(ids) == len(set(ids))


async def test_body_default_limit_not_required(client: httpx.AsyncClient) -> None:
    """未声明的查询参数被忽略（extra 不报错），已声明的才校验。"""
    response = await client.get("/items/42?unknown=1&limit=5")
    assert response.status_code == 200
    assert response.json()["limit"] == 5


async def test_dict_annotation_is_treated_as_body() -> None:
    app = App(title="dict-body", version="0", openapi_url="")

    @app.post("/raw")
    async def raw(payload: dict) -> dict[str, object]:
        return {"keys": sorted(payload)}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/raw", json={"b": 1, "a": 2})
    assert response.status_code == 200
    assert response.json() == {"keys": ["a", "b"]}


async def test_body_marker_explicit() -> None:
    app = App(title="body", version="0", openapi_url="")
    register_exception_handlers(app)

    @app.post("/explicit")
    async def explicit(payload: Payload = Body()) -> dict[str, str]:
        return {"email": payload.email}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/explicit", json={"email": "a@b.c"})
    assert response.status_code == 200
    assert response.json() == {"email": "a@b.c"}
