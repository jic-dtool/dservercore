"""Identity of the creator of a dataset.

A dataset names its creator in its administrative metadata (see
``dtoolcore.identity``): an identity such as an ORCID iD, when it was set
and, once the holder of the identity confirmed it, a token signed by an
issuer. The functions below set and confirm the identity of datasets this
server has registered. The dataset in storage is what counts: it is updated
first and the index (the SQL table and the search and retrieve plugins)
follows from it.

Who the users are is known to the extensions implementing
:class:`dservercore.IdentityProviderABC` (token generators), not to the
core.
"""

import base64
import json
import logging

from flask import current_app

import dtoolcore
import dtoolcore.identity

from dservercore import (
    sql_db,
    AuthorizationError,
    ValidationError,
    UnknownURIError,
)
from dservercore.date_utils import _naive_utc_from_timestamp
from dservercore.sql_models import Dataset
import dservercore.utils_auth

logger = logging.getLogger(__name__)

CONFIRMATION_KEYS = dtoolcore.identity.CONFIRMATION_KEYS
CREATOR_KEYS = dtoolcore.identity.CREATOR_KEYS


#############################################################################
# Identity providers
#############################################################################

def _providers():
    return getattr(current_app, "identity_providers", [])


def identity_of(jwt_claims):
    """Return the identity a dserver token was issued for, or None.

    :returns: dictionary with the keys "scheme" and "id"
    """
    if not jwt_claims:
        return None
    for provider in _providers():
        try:
            identity = provider.identity_of(jwt_claims)
        except Exception as e:
            logger.warning("Identity provider %s failed: %s", provider, e)
            continue
        if identity and identity.get("id") and identity.get("scheme"):
            return {"scheme": identity["scheme"], "id": identity["id"]}
    return None


def current_identity():
    """Return the identity of the user of the current request, or None."""
    try:
        claims = dservercore.utils_auth.get_jwt()
    except Exception:  # no request, or no token in it
        return None
    return identity_of(claims)


def signing_keys():
    """Return the public keys to verify confirmations with."""
    keys = {}
    for provider in _providers():
        try:
            for jwk in provider.signing_keys():
                keys[(jwk.get("iss"), jwk.get("kid"))] = jwk
        except Exception as e:
            logger.warning("No signing keys from %s: %s", provider, e)
    return list(keys.values())


def confirmation_methods():
    """Return how the user of the current request can confirm a creator.

    "provider": the identity provider signs, in a web browser; "server":
    this server vouches for the login.
    """
    if current_identity() is None:
        return []
    methods = []
    if any(p.provider_signs_confirmations for p in _providers()):
        methods.append("provider")
    methods.append("server")
    return methods


def _verify(token, nonce, expected_id, issuer):
    """Return the claims of a confirmation token; raise ValidationError."""
    issuer = (issuer or "").rstrip("/")
    for provider in _providers():
        issuers = [i.rstrip("/") for i in provider.confirmation_issuers()]
        if issuer in issuers:
            try:
                claims = provider.verify_confirmation(
                    token, nonce, expected_id)
            except ValidationError:
                raise
            except Exception as e:
                raise ValidationError(
                    "The confirmation could not be verified: {}".format(e))
            if (claims.get("iss") or "").rstrip("/") != issuer:
                raise ValidationError(
                    "The confirmation was issued by {}, not by {}".format(
                        claims.get("iss"), issuer))
            return claims
    raise ValidationError(
        "This server does not verify confirmations issued by {}".format(
            issuer or "nobody"))


#############################################################################
# Registration
#############################################################################

def verified_creator_fields(dataset_info):
    """Return the creator identity of a dataset as this server indexes it.

    The claim (identity and when it was set) is taken as it is: it is a
    claim. The confirmation is only kept if this server can verify the
    token for the identity and the content of the dataset; a server must
    never list an identity as confirmed because a client said so.

    :param dataset_info: dataset information as passed to register_dataset
    :returns: dictionary with all creator keys; those not set are None
    """
    fields = dict.fromkeys(CREATOR_KEYS)
    if not dataset_info.get("creator_id") \
            or not dataset_info.get("creator_scheme"):
        return fields

    for key in dtoolcore.identity.CLAIM_KEYS:
        fields[key] = dataset_info.get(key)
    if fields["creator_set_at"] is not None:
        fields["creator_set_at"] = float(fields["creator_set_at"])

    token = dataset_info.get("creator_confirmation_token")
    issuer = dataset_info.get("creator_confirmation_issuer")
    if not token or not issuer:
        return fields

    try:
        nonce = dtoolcore.identity.confirmation_nonce(
            dataset_info["uuid"], dataset_info["manifest"],
            fields["creator_id"])
        claims = _verify(token, nonce, fields["creator_id"], issuer)
    except Exception as e:
        logger.warning(
            "Not indexing the confirmation of creator %s of %s: %s",
            fields["creator_id"], dataset_info.get("uri"), e)
        return fields

    fields["creator_confirmed_at"] = float(claims["iat"])
    fields["creator_confirmation_issuer"] = issuer.rstrip("/")
    fields["creator_confirmation_token"] = token
    return fields


def creator_columns(dataset_info):
    """Return the creator identity as values of the dataset SQL table."""
    columns = {key: dataset_info.get(key) for key in CREATOR_KEYS}
    for key in ("creator_set_at", "creator_confirmed_at"):
        if columns[key] is not None:
            columns[key] = _naive_utc_from_timestamp(columns[key])
    return columns


#############################################################################
# Setting and confirming
#############################################################################

def _dataset_obj(uri):
    dataset = Dataset.query.filter_by(uri=uri).first()
    if dataset is None:
        raise UnknownURIError()
    return dataset


def get_creator(uri):
    """Return the creator identity of a dataset as indexed by this server."""
    return _dataset_obj(uri).creator_as_dict()


def _reindex(dataset):
    """Register the dataset again, from what is in storage."""
    from dservercore.utils import generate_dataset_info, register_dataset
    base_uri = dataset.uri.rsplit("/", 1)[0]
    register_dataset(generate_dataset_info(dataset, base_uri))


def _load(uri):
    try:
        return dtoolcore.DataSet.from_uri(uri)
    except Exception as e:
        raise ValidationError(
            "Could not read dataset {} from storage: {}".format(uri, e))


def may_set_creator(username, uri):
    """Return True if the user may set the creator identity of the dataset.

    Administrators and the user who uploaded the dataset may; the uploader
    needs to still have register permissions on the base URI.
    """
    if dservercore.utils_auth.has_admin_rights(username):
        return True
    dataset = _dataset_obj(uri)
    if dataset.uploaded_by is None or dataset.uploaded_by != username:
        return False
    return dservercore.utils_auth.may_register(
        username, uri.rsplit("/", 1)[0])


def set_creator_for_uri_by_user(username, uri, scheme, identifier):
    """Set the creator identity of a dataset: a claim.

    :raises: UnknownURIError if the dataset is not registered;
             AuthorizationError if the user may not set the identity, or the
             identity has been confirmed and the user is no administrator;
             ValidationError if the identity is not valid or the dataset
             could not be updated in storage
    """
    indexed = _dataset_obj(uri)
    if not may_set_creator(username, uri):
        raise AuthorizationError()
    is_admin = dservercore.utils_auth.has_admin_rights(username)

    dataset = _load(uri)
    confirmed = indexed.creator_confirmed_at is not None \
        or dtoolcore.identity.has_confirmation(dataset.admin_metadata)
    if confirmed and not is_admin:
        raise AuthorizationError()

    try:
        dataset.put_creator(scheme, identifier, replace_confirmed=is_admin)
    except dtoolcore.DtoolCoreValueError as e:
        raise ValidationError(str(e))
    except Exception as e:
        raise ValidationError(
            "Could not update dataset {} in storage: {}".format(uri, e))

    _reindex(dataset)
    logger.info("%s set the creator of %s to %s", username, uri, identifier)
    return get_creator(uri)


def creator_confirmation_nonce(uri):
    """Return the nonce a confirmation of the creator of a dataset carries.

    :raises: UnknownURIError if the dataset is not registered;
             ValidationError if it has no creator identity
    """
    indexed = _dataset_obj(uri)
    if not indexed.creator_id:
        raise ValidationError("The dataset has no creator identity to confirm")
    manifest = current_app.retrieve.get_manifest(uri)
    return dtoolcore.identity.confirmation_nonce(
        indexed.uuid, manifest, indexed.creator_id)


def store_creator_confirmation(uri, issuer, token):
    """Verify a confirmation of the creator of a dataset and store it.

    The token is the authorization: whoever holds a token that an accepted
    issuer signed for the identity in the dataset and for this dataset, is
    the holder of that identity.

    :param issuer: who signed the token
    :param token: compact JSON Web Signature
    :raises: UnknownURIError if the dataset is not registered;
             ValidationError if the token is not valid or the dataset could
             not be updated in storage
    """
    _dataset_obj(uri)
    dataset = _load(uri)
    if not dtoolcore.identity.has_claim(dataset.admin_metadata):
        raise ValidationError("The dataset has no creator identity to confirm")

    claims = _verify(
        token, dataset.creator_confirmation_nonce(),
        dataset.admin_metadata["creator_id"], issuer)

    try:
        dataset.put_creator_confirmation(issuer, token, claims["iat"])
    except Exception as e:
        raise ValidationError(
            "Could not update dataset {} in storage: {}".format(uri, e))

    _reindex(dataset)
    logger.info("Creator %s of %s confirmed by %s",
                dataset.admin_metadata["creator_id"], uri, issuer)
    return get_creator(uri)


def confirm_creator_by_server(uri, identity=None):
    """Confirm the creator of a dataset with the signature of this server.

    The server vouches for the login of the user: it signs that the user,
    who proved to hold the identity when logging in, confirmed being the
    creator.

    :param identity: identity of the user (default: of the user of the
                     current request)
    :raises: UnknownURIError if the dataset is not registered;
             AuthorizationError if the user does not hold the identity of
             the creator; ValidationError if the dataset has no creator
             identity or this server cannot sign
    """
    indexed = _dataset_obj(uri)
    if identity is None:
        identity = current_identity()
    if not indexed.creator_id:
        raise ValidationError("The dataset has no creator identity to confirm")
    if identity is None or identity["id"] != indexed.creator_id:
        raise AuthorizationError()

    nonce = creator_confirmation_nonce(uri)
    for provider in _providers():
        token = provider.sign_confirmation(identity, nonce)
        if token:
            return store_creator_confirmation(
                uri, _token_issuer(token), token)
    raise ValidationError("This server cannot sign confirmations")


def _token_issuer(token):
    """Return who a token names as its issuer, without verifying it."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return claims["iss"]
    except Exception:
        raise ValidationError("Not a confirmation token")


def confirmation_url(uri, return_url=None):
    """Return where the user confirms with the identity provider, or None."""
    for provider in _providers():
        url = provider.confirmation_url(uri, return_url=return_url)
        if url:
            return url
    return None


def claim_creator_for_uploader(uri):
    """Record the uploader of a dataset as its creator, if they are known.

    Called after a user has uploaded a dataset through this server. A
    dataset without a creator identity gets the identity of the user; if
    the dataset then names the identity of the user, the server confirms it.
    Never raises: the upload has succeeded.

    :returns: the creator identity as indexed, or None if nothing was done
    """
    try:
        identity = current_identity()
        if identity is None:
            return None
        indexed = _dataset_obj(uri)
        if not indexed.creator_id:
            dataset = _load(uri)
            dataset.put_creator(identity["scheme"], identity["id"])
            _reindex(dataset)
            indexed = _dataset_obj(uri)
        if indexed.creator_id != identity["id"] \
                or indexed.creator_confirmed_at is not None:
            return indexed.creator_as_dict()
        return confirm_creator_by_server(uri, identity)
    except Exception as e:
        sql_db.session.rollback()
        logger.warning(
            "Could not record the uploader as creator of %s: %s", uri, e)
        return None
