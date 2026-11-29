"""TS 类型生成：契约 → 前端类型的稳定性。"""

from __future__ import annotations

from swiftapi.core.docs.tsgen import generate_typescript

SPEC = {
    "openapi": "3.1.0",
    "info": {"title": "demo", "version": "1.0"},
    "paths": {
        "/users": {
            "post": {
                "operationId": "users.create_user",
                "requestBody": {
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/UserCreate"}}}
                },
                "responses": {
                    "201": {
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/UserOut"}}}
                    }
                },
            }
        }
    },
    "components": {
        "schemas": {
            "UserCreate": {
                "type": "object",
                "required": ["email"],
                "properties": {"email": {"type": "string"}, "age": {"type": "integer"}},
            },
            "UserOut": {
                "type": "object",
                "required": ["id", "email"],
                "properties": {"id": {"type": "string"}, "email": {"type": "string"}},
            },
        }
    },
}


def test_generates_interfaces() -> None:
    output = generate_typescript(SPEC)
    assert "export interface UserCreate {" in output
    assert "  email: string;" in output
    assert "  age?: number;" in output
    assert "export interface UserOut {" in output


def test_generates_operations() -> None:
    output = generate_typescript(SPEC)
    assert '"users.create_user": {' in output
    assert 'method: "POST";' in output
    assert 'path: "/users";' in output
    assert "body: UserCreate;" in output
    assert "response: UserOut;" in output


def test_is_deterministic() -> None:
    assert generate_typescript(SPEC) == generate_typescript(SPEC)
