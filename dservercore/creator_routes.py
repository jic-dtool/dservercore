"""Routes for the identity of the creator of a dataset"""
from flask_smorest import abort

from dservercore.utils_auth import (
    jwt_required,
    get_jwt_identity,
)

from dservercore import AuthorizationError, UnknownURIError, ValidationError
from dservercore.blueprint import Blueprint
from dservercore.schemas import (
    CreatorSchema,
    CreatorRequestSchema,
    CreatorConfirmationRequestSchema,
    CreatorConfirmationSchema,
)
import dservercore.identity
import dservercore.utils_auth
from dservercore.utils import url_suffix_to_uri

bp = Blueprint("creators", __name__, url_prefix="/creators")


def _user_and_uri(uri):
    username = get_jwt_identity()
    if not dservercore.utils_auth.user_exists(username):
        # Unregistered users should see 401.
        abort(401)
    return username, url_suffix_to_uri(uri)


@bp.route("/<path:uri>", methods=["GET"])
@bp.response(200, CreatorSchema)
@bp.alt_response(401, description="Not registered")
@bp.alt_response(403, description="No permissions")
@bp.alt_response(404, description="Not found")
@jwt_required()
def creator(uri):
    """Request the identity of the creator of a dataset.

    The identity is a claim unless it is confirmed; the confirmation token
    is the signature of its issuer and can be verified by anyone.
    """
    username, uri = _user_and_uri(uri)
    if not dservercore.utils_auth.may_access(username, uri):
        abort(403)
    try:
        return dservercore.identity.get_creator(uri)
    except UnknownURIError:
        abort(404)


@bp.route("/<path:uri>", methods=["PUT"])
@bp.arguments(CreatorRequestSchema)
@bp.response(200, CreatorSchema)
@bp.alt_response(400, description="Identity not valid")
@bp.alt_response(401, description="Not registered")
@bp.alt_response(403, description="No permissions")
@bp.alt_response(404, description="Not found")
@jwt_required()
def set_creator(request_data, uri):
    """Set the identity of the creator of a dataset.

    This is a claim. The user who uploaded the dataset and administrators
    may make it; only administrators may replace a confirmed identity.
    """
    username, uri = _user_and_uri(uri)
    if not dservercore.utils_auth.has_admin_rights(username) \
            and not dservercore.utils_auth.may_access(username, uri):
        abort(403)
    try:
        return dservercore.identity.set_creator_for_uri_by_user(
            username, uri, request_data["scheme"], request_data["id"])
    except AuthorizationError:
        abort(403)
    except UnknownURIError:
        abort(404)
    except ValidationError as message:
        abort(400, message=str(message))


@bp.route("/<path:uri>/confirmation", methods=["POST"])
@bp.arguments(CreatorConfirmationRequestSchema)
@bp.response(200, CreatorConfirmationSchema)
@bp.alt_response(202, schema=CreatorConfirmationSchema,
                 description="Confirm in a web browser")
@bp.alt_response(400, description="Nothing to confirm")
@bp.alt_response(401, description="Not registered")
@bp.alt_response(403, description="Not the creator")
@bp.alt_response(404, description="Not found")
@jwt_required()
def confirm_creator(request_data, uri):
    """Confirm being the creator of a dataset.

    Any user who logged in with the identity the dataset names as its
    creator may confirm it. If the identity provider signs such statements,
    the answer (202) holds a `confirmation_url` to open in a web browser;
    the signature of the provider is then stored in the dataset. Otherwise,
    or with the method "server", this server signs that the user logged in
    with the identity.
    """
    username, uri = _user_and_uri(uri)
    method = request_data.get("method")
    if method not in (None, "server", "provider"):
        abort(400, message="Unknown confirmation method")

    try:
        creator = dservercore.identity.get_creator(uri)
        if not creator["creator_id"]:
            abort(400, message="The dataset has no creator identity to "
                               "confirm")
        identity = dservercore.identity.current_identity()
        if identity is None or identity["id"] != creator["creator_id"]:
            abort(403)

        if method != "server":
            url = dservercore.identity.confirmation_url(
                uri, return_url=request_data.get("return_url"))
            if url is not None:
                return dict(creator, confirmation_url=url), 202
            if method == "provider":
                abort(400, message="The identity provider does not sign "
                                   "confirmations")

        creator = dservercore.identity.confirm_creator_by_server(
            uri, identity)
        return dict(creator, confirmation_url=None)
    except AuthorizationError:
        abort(403)
    except UnknownURIError:
        abort(404)
    except ValidationError as message:
        abort(400, message=str(message))
