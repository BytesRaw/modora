# SPDX-License-Identifier: Apache-2.0
"""REST routes under ``/api/v1`` (see :mod:`modora.http.rest`)."""

from __future__ import annotations

from typing import Any

from starlette.responses import Response

from modora.http import Controller, api_scoped, check_api_scope, request, route
from modora.http import rest as api
from modora.http.responses import RawJSON


class Rest(Controller):
    @route("/api/v1/openapi.json", type="json", auth="user", methods=["GET"])
    def openapi(self) -> RawJSON:
        return api.openapi_document(request.env)

    @route("/api/v1/{model}", type="json", auth="user", methods=["GET"])
    def search(self, model: str) -> Any:
        check_api_scope(model, write=False)
        return api.list_records(request.env, model, request.query)

    @route("/api/v1/{model}", type="json", auth="user", methods=["POST"])
    @api_scoped
    def create(self, model: str) -> Response:
        check_api_scope(model, write=True)
        rows, ids = api.create_records(request.env, model, request.json)
        headers = {}
        if len(ids) == 1:
            headers = {"Location": f"{api.PREFIX}/{model}/{ids[0]}",
                       **api.etag(request.env, model, ids[0])}  # fmt: skip
        return request.make_json_response(rows, status=201, headers=headers)

    @route("/api/v1/{model}/{record_id:int}", type="json", auth="user", methods=["GET"])
    def read(self, model: str, record_id: int) -> Any:
        check_api_scope(model, write=False)
        values = api.read_record(request.env, model, record_id, request.query)
        headers = api.etag(request.env, model, record_id)
        return request.make_json_response(values, headers=headers)

    @route("/api/v1/{model}/{record_id:int}", type="json", auth="user", methods=["PATCH"])
    @api_scoped
    def update(self, model: str, record_id: int) -> Any:
        check_api_scope(model, write=True)
        values = api.update_record(
            request.env, model, record_id, request.json, request.headers.get("if-match")
        )
        headers = api.etag(request.env, model, record_id)
        return request.make_json_response(values, headers=headers)

    @route("/api/v1/{model}/{record_id:int}", type="json", auth="user", methods=["DELETE"])
    @api_scoped
    def delete(self, model: str, record_id: int) -> Response:
        check_api_scope(model, write=True)
        api.delete_record(request.env, model, record_id, request.headers.get("if-match"))
        return Response(status_code=204)
