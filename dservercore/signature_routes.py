"""Routes for the signatures of a dataset"""
from flask_smorest import abort

from dservercore.utils_auth import (
    jwt_required,
    get_jwt_identity,
)

from dservercore import AuthorizationError, UnknownURIError, ValidationError
from dservercore.blueprint import Blueprint
from dservercore.schemas import (
    SignatureSchema,
    SignaturesSchema,
    SignatureRecordSchema,
    SignatureRequestSchema,
    SignatureRequestResponseSchema,
)
import dservercore.signatures
import dservercore.utils_auth
from dservercore.utils import url_suffix_to_uri

bp = Blueprint("signatures", __name__, url_prefix="/signatures")


def _user_and_uri(uri):
    username = get_jwt_identity()
    if not dservercore.utils_auth.user_exists(username):
        # Unregistered users should see 401.
        abort(401)
    return username, url_suffix_to_uri(uri)


@bp.route("/<path:uri>", methods=["GET"])
@bp.response(200, SignaturesSchema)
@bp.alt_response(401, description="Not registered")
@bp.alt_response(403, description="No permissions")
@bp.alt_response(404, description="Not found")
@jwt_required()
def signatures(uri):
    """Request the signatures of a dataset.

    The answer holds the creator the dataset names, a claim made when the
    dataset was built, and the signatures this server verified. The token
    of a signature is signed by its issuer for the statement and can be
    verified by anyone. `readme_changed` tells whether the README has
    changed since signing.
    """
    username, uri = _user_and_uri(uri)
    if not dservercore.utils_auth.may_access(username, uri):
        abort(403)
    try:
        return dservercore.signatures.get_signatures(uri)
    except UnknownURIError:
        abort(404)


@bp.route("/<path:uri>", methods=["POST"])
@bp.arguments(SignatureRecordSchema)
@bp.response(201, SignatureSchema)
@bp.alt_response(400, description="Signature not valid")
@bp.alt_response(401, description="Not registered")
@bp.alt_response(403, description="No permissions")
@bp.alt_response(404, description="Not found")
@jwt_required()
def store_signature(request_data, uri):
    """Add a signature obtained elsewhere to a dataset.

    The server verifies the signature, writes it to the dataset in storage
    and indexes it. The token is the authorization: only the holder of an
    identity can obtain it.
    """
    username, uri = _user_and_uri(uri)
    if not dservercore.utils_auth.may_access(username, uri):
        abort(403)
    try:
        return dservercore.signatures.store_signature(
            uri, request_data.get("statement"), request_data.get("issuer"),
            request_data.get("token"))
    except UnknownURIError:
        abort(404)
    except ValidationError as message:
        abort(400, message=str(message))


@bp.route("/<path:uri>/request", methods=["POST"])
@bp.arguments(SignatureRequestSchema)
@bp.response(200, SignatureRequestResponseSchema)
@bp.alt_response(202, schema=SignatureRequestResponseSchema,
                 description="Sign in a web browser")
@bp.alt_response(400, description="Cannot sign that way")
@bp.alt_response(401, description="Not registered")
@bp.alt_response(403, description="May not sign")
@bp.alt_response(404, description="Not found")
@jwt_required()
def request_signature(request_data, uri):
    """Sign a dataset with the identity the user logged in with.

    As "creator" signs who the dataset names as its creator or, if it names
    nobody, who uploaded it. If the identity provider signs such
    statements, the answer (202) holds a `signing_url` to open in a web
    browser; the signature of the provider is then added to the dataset.
    Otherwise, or with the method "server", this server signs that the user
    logged in with the identity, and the answer holds the `signature`.
    """
    username, uri = _user_and_uri(uri)
    # Without access a dataset is not known to exist, whoever it names.
    if not dservercore.utils_auth.may_access(username, uri):
        abort(403)
    method = request_data.get("method")
    if method not in (None, "server", "provider"):
        abort(400, message="Unknown signing method")
    role = request_data.get("role") or dservercore.signatures.ROLE_CREATOR
    if role not in dservercore.signatures.ROLES:
        abort(400, message="Unknown role")

    try:
        identity = dservercore.signatures.current_identity()
        if identity is None or not dservercore.signatures.may_sign(
                username, identity, uri, role):
            abort(403)

        if method != "server":
            url = dservercore.signatures.signing_url(
                uri, return_url=request_data.get("return_url"))
            if url is not None:
                return {"signing_url": url, "signature": None}, 202
            if method == "provider":
                abort(400, message="The identity provider does not sign "
                                   "datasets")

        signature = dservercore.signatures.sign_by_server(
            uri, identity, username)
        return {"signing_url": None, "signature": signature}
    except AuthorizationError:
        abort(403)
    except UnknownURIError:
        abort(404)
    except ValidationError as message:
        abort(400, message=str(message))
