"""Routes for identities: of the user, and the keys to verify them with"""
from flask import abort

from dservercore.utils_auth import (
    jwt_required,
    get_jwt_identity,
)

from dservercore.blueprint import Blueprint
from dservercore.schemas import IdentitySchema, JWKSSchema
import dservercore.signatures
import dservercore.utils_auth

bp = Blueprint("identity", __name__, url_prefix="/identity")


@bp.route("/keys", methods=["GET"])
@bp.response(200, JWKSSchema)
def keys():
    """Return the public keys to verify signatures of datasets with.

    A JSON Web Key Set with the key of this server and the keys of the
    identity provider this server has seen, each naming its issuer ("iss").
    The keys of an identity provider are best taken from the provider; this
    is an archive of those it no longer publishes, and as trustworthy as
    this server.

    This does not require authorization."""
    return {"keys": dservercore.signatures.signing_keys()}


@bp.route("/me", methods=["GET"])
@bp.response(200, IdentitySchema)
@bp.alt_response(401, description="Not registered")
@jwt_required()
def me():
    """Return the identity the authenticated user logged in with.

    `id` is what a dataset names as `creator_id` if the user is its
    creator, and the `subject` of the signatures of the user; it is null if
    the login does not establish an identity."""
    if not dservercore.utils_auth.user_exists(get_jwt_identity()):
        abort(401)
    identity = dservercore.signatures.current_identity() or {}
    return {
        "scheme": identity.get("scheme"),
        "id": identity.get("id"),
        "signing_methods": dservercore.signatures.signing_methods(),
    }
