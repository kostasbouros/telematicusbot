"""Staff-managed content and publication routes. K1 review and pointer rules remain in db.py."""
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict

import db
from eva_api import chat, dbcall, etag
from eva_api.auth import access
from eva_api.openapi import problems_for

router = APIRouter()
VIEWER = access(("admin:read",), role="viewer", permission="content:read")
EDITOR = access(("admin:write",), role="editor", permission="content:write")
ERRORS = problems_for(401, 403, 404, 409, 422, 429, 503, 500)


def _route(method, path, functions, operation_id, summary, role, *, cached=False, status_code=None):
    responses = dict(ERRORS)
    if cached:
        responses[304] = {"description": "Not modified (If-None-Match matched)."}
    extra = {"x-db-functions": functions, "x-min-role": role,
             "security": [{"bearerAuth": ["admin:read" if role == "viewer" else "admin:write"]}]}
    options = {"operation_id": operation_id, "tags": ["content"], "summary": summary, "responses": responses,
               "openapi_extra": extra}
    if status_code is not None:
        options["status_code"] = status_code
    return getattr(router, method)(path, **options)


class Category(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    position: int | None = None
    purpose: str = "knowledge"  # fixed at creation; db validates it (its own message reaches the caller)


class CategoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    position: int | None = None
    active: bool | None = None


class ItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    body: str
    position: int | None = None
    flags: list[str] | None = None


class ItemUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = None
    position: int | None = None
    active: bool | None = None
    category_id: int | None = None
    language: str | None = None
    tags: list[str] | None = None
    product: str | None = None  # one id or several, comma-separated; "" = shared by every product; None = unchanged (db validates)


class RevisionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str
    flags: list[str] | None = None


class RevisionMove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str


class RevisionApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_due: str | None = None
    expires_at: str | None = None
    confidence: str | None = None
    source_ref: str | None = None


class Publish(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str


@_route("get", "/v1/content/categories", ["list_categories"], "get_content_categories",
        "Categories, including archived when requested", "viewer", cached=True)
def list_categories(request: Request, include_archived: Annotated[bool, Query(alias="include-archived")] = True,
                    _=Depends(VIEWER)):
    return etag.respond(request, {"items": dbcall.call(db.list_categories, include_archived)})


@_route("post", "/v1/content/categories", ["create_category"], "post_content_categories",
        "Create a content category", "editor", status_code=201)
def create_category(body: Category, request: Request,
                    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128,
                                                           pattern=r"^[A-Za-z0-9_-]{8,128}$")],
                    principal=Depends(EDITOR)):
    payload = body.model_dump()

    def run():
        return {"category_id": dbcall.call(db.create_category, body.name, body.position, body.purpose)}

    return chat.keyed(request, principal, "/v1/content/categories", payload, run)


@_route("patch", "/v1/content/categories/{id}", ["update_category"], "patch_content_categories_id",
        "Update or archive a content category", "editor", status_code=204)
def update_category(category_id: Annotated[int, Path(alias="id")], body: CategoryUpdate,
                    _=Depends(EDITOR)):
    dbcall.call(db.update_category, category_id, **body.model_dump(exclude_unset=True))
    return Response(status_code=204)


@_route("get", "/v1/content/categories/{id}/items", ["list_items"], "get_content_categories_id_items",
        "Items in a content category", "viewer", cached=True)
def list_items(category_id: Annotated[int, Path(alias="id")], request: Request,
               include_archived: Annotated[bool, Query(alias="include-archived")] = True, _=Depends(VIEWER)):
    return etag.respond(request, {"items": dbcall.call(db.list_items, category_id, include_archived)})


@_route("post", "/v1/content/categories/{id}/items", ["create_item"], "post_content_categories_id_items",
        "Create a draft content item", "editor", status_code=201)
def create_item(category_id: Annotated[int, Path(alias="id")], body: ItemCreate, request: Request,
                idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128,
                                                       pattern=r"^[A-Za-z0-9_-]{8,128}$")],
                principal=Depends(EDITOR)):
    payload = {"category_id": category_id, **body.model_dump(), "actor": principal.actor}

    def run():
        return {"item_id": dbcall.call(db.create_item, category_id, body.title, body.body, body.position,
                                       actor=principal.actor, flags=body.flags)}

    return chat.keyed(request, principal, "/v1/content/categories/{id}/items", payload, run)


@_route("patch", "/v1/content/items/{id}", ["update_item"], "patch_content_items_id",
        "Update content-item metadata", "editor", status_code=204)
def update_item(item_id: Annotated[int, Path(alias="id")], body: ItemUpdate, _=Depends(EDITOR)):
    dbcall.call(db.update_item, item_id, **body.model_dump(exclude_unset=True))
    return Response(status_code=204)


@_route("get", "/v1/content/items/{id}/revisions", ["list_revisions"], "get_content_items_id_revisions",
        "Revisions of a content item", "viewer", cached=True)
def list_revisions(item_id: Annotated[int, Path(alias="id")], request: Request, _=Depends(VIEWER)):
    return etag.respond(request, {"items": dbcall.call(db.list_revisions, item_id)})


@_route("post", "/v1/content/items/{id}/revisions", ["add_revision"], "post_content_items_id_revisions",
        "Append a draft revision", "editor", status_code=201)
def add_revision(item_id: Annotated[int, Path(alias="id")], body: RevisionCreate, request: Request,
                 idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128,
                                                        pattern=r"^[A-Za-z0-9_-]{8,128}$")],
                 principal=Depends(EDITOR)):
    payload = {"item_id": item_id, **body.model_dump(), "actor": principal.actor}

    def run():
        return {"revision_id": dbcall.call(db.add_revision, item_id, body.body, principal.actor, body.flags)}

    return chat.keyed(request, principal, "/v1/content/items/{id}/revisions", payload, run)


@_route("post", "/v1/content/revisions/{id}/transitions", ["move_revision"],
        "post_content_revisions_id_transitions", "Submit, return or retire a revision", "editor", status_code=204)
def move_revision(revision_id: Annotated[int, Path(alias="id")], body: RevisionMove, _=Depends(EDITOR)):
    dbcall.call(db.move_revision, revision_id, body.action)
    return Response(status_code=204)


@_route("post", "/v1/content/revisions/{id}/approval", ["approve_revision"],
        "post_content_revisions_id_approval", "Approve a revision under the K1 review rule", "editor", status_code=204)
def approve_revision(revision_id: Annotated[int, Path(alias="id")], body: RevisionApproval,
                     principal=Depends(EDITOR)):
    dbcall.call(db.approve_revision, revision_id, principal.actor, body.review_due, body.expires_at,
                body.confidence, body.source_ref)
    return Response(status_code=204)


@_route("post", "/v1/content/publications", ["publish"], "post_content_publications",
        "Publish approved content; replay-safe with Idempotency-Key", "editor", status_code=201)
def publish(body: Publish, request: Request, principal=Depends(EDITOR)):
    payload = {"actor": principal.actor, "reason": body.reason}
    return chat.keyed(request, principal, "/v1/content/publications", payload,
                      lambda: {"publication_id": dbcall.call(db.publish, principal.actor, body.reason)})


@_route("get", "/v1/content/publications", ["list_publications"], "get_content_publications",
        "Publication history", "viewer", cached=True)
def list_publications(request: Request, limit: Annotated[int, Query(ge=1, le=200)] = 20, _=Depends(VIEWER)):
    return etag.respond(request, {"items": dbcall.call(db.list_publications, limit)})


@_route("get", "/v1/content/publication-preview", ["publish_preview"], "get_content_publication_preview",
        "Changes a publication would make", "viewer", cached=True)
def publish_preview(request: Request, _=Depends(VIEWER)):
    return etag.respond(request, {"items": dbcall.call(db.publish_preview)})


@_route("get", "/v1/content/expiring", ["expiry_queue"], "get_content_expiring",
        "Approved content due for review or expiry", "viewer", cached=True)
def expiry_queue(request: Request, now: Annotated[str | None, Query(max_length=40)] = None,
                 warn_days: Annotated[int, Query(alias="warn-days")] = 14, _=Depends(VIEWER)):
    return etag.respond(request, {"items": dbcall.call(db.expiry_queue, now, warn_days)})


@_route("get", "/v1/content/unverified", ["unverified_items"], "get_content_unverified",
        "Published content marked unverified", "viewer", cached=True)
def unverified_items(request: Request, _=Depends(VIEWER)):
    return etag.respond(request, {"items": dbcall.call(db.unverified_items)})


@_route("get", "/v1/content/never-verified", ["never_verified"], "get_content_never_verified",
        "Published content that has never been verified", "viewer", cached=True)
def never_verified(request: Request, _=Depends(VIEWER)):
    return etag.respond(request, {"items": dbcall.call(db.never_verified)})
