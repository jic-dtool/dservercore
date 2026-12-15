"""Signatures of datasets: who vouches for a frozen dataset.

A dataset may name the identity of its creator in its administrative
metadata (``creator_scheme``, ``creator_id``, e.g. an ORCID iD). This is a
claim made before the dataset was frozen. A *signature* is what backs it: a
write-once record next to the frozen dataset, holding a statement about the
dataset and a token that an issuer (an identity provider, or a server
vouching for a login) signed for that statement. See ``dtoolcore.signature``.

The functions below index and add signatures of datasets this server has
registered. The dataset in storage is what counts: a signature is written
there first and the index (the SQL table and the search and retrieve
plugins) follows from it. The index only ever lists signatures this server
verified, for the dataset as it was registered.

Who the users are is known to the extensions implementing
:class:`dservercore.IdentityProviderABC` (token generators), not to the
core.
"""

import base64
import json
import logging

from flask import current_app

import dtoolcore
import dtoolcore.signature

from dservercore import (
    sql_db,
    AuthorizationError,
    ValidationError,
    UnknownURIError,
)
from dservercore.date_utils import _naive_utc_from_timestamp
from dservercore.sql_models import Dataset, Signature
import dservercore.utils_auth

logger = logging.getLogger(__name__)

CREATOR_KEYS = dtoolcore.signature.CREATOR_KEYS
ROLE_CREATOR = dtoolcore.signature.ROLE_CREATOR
ROLES = (ROLE_CREATOR,)

# What dataset summaries tell about a signature.
SIGNATURE_SUMMARY_KEYS = (
    "name", "role", "scheme", "subject", "issuer", "signed_at")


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


def _current_username():
    try:
        return dservercore.utils_auth.get_jwt_identity()
    except Exception:  # no request, or no token in it
        return None


def signing_keys():
    """Return the public keys to verify signatures with."""
    keys = {}
    for provider in _providers():
        try:
            for jwk in provider.signing_keys():
                keys[(jwk.get("iss"), jwk.get("kid"))] = jwk
        except Exception as e:
            logger.warning("No signing keys from %s: %s", provider, e)
    return list(keys.values())


def signing_methods():
    """Return how the user of the current request can sign a dataset.

    "provider": the identity provider signs, in a web browser; "server":
    this server vouches for the login.
    """
    if current_identity() is None:
        return []
    methods = []
    if any(p.provider_signs for p in _providers()):
        methods.append("provider")
    methods.append("server")
    return methods


def _verify(token, nonce, expected_id, issuer):
    """Return the claims of the token of a signature; raise ValidationError."""
    issuer = (issuer or "").rstrip("/")
    for provider in _providers():
        issuers = [i.rstrip("/") for i in provider.signature_issuers()]
        if issuer in issuers:
            try:
                claims = provider.verify_signature(token, nonce, expected_id)
            except ValidationError:
                raise
            except Exception as e:
                raise ValidationError(
                    "The signature could not be verified: {}".format(e))
            if (claims.get("iss") or "").rstrip("/") != issuer:
                raise ValidationError(
                    "The signature was issued by {}, not by {}".format(
                        claims.get("iss"), issuer))
            return claims
    raise ValidationError(
        "This server does not verify signatures issued by {}".format(
            issuer or "nobody"))


def _verify_record(record, uuid, manifest):
    """Verify a signature record for a dataset.

    :returns: the record as stored and the claims of its token
    :raises: ValidationError if the signature is not valid for the dataset
             or this server cannot verify it
    """
    try:
        dtoolcore.signature.validate_record(record)
        record = dtoolcore.signature.signature_record(
            record["statement"], record["issuer"], record["token"])
        statement = record["statement"]
        dtoolcore.signature.check_statement(statement, uuid, manifest)
    except (ValueError,
            dtoolcore.signature.SignatureVerificationError) as e:
        raise ValidationError(str(e))
    claims = _verify(
        record["token"], dtoolcore.signature.statement_nonce(statement),
        statement["subject"], record["issuer"])
    try:
        float(claims["iat"])
    except (KeyError, TypeError, ValueError):
        raise ValidationError("The signature does not say when it was made")
    return record, claims


#############################################################################
# Registration
#############################################################################

def creator_columns(dataset_info):
    """Return the named creator as values of the dataset SQL table.

    The named creator is taken from the dataset as it is: it is a claim.
    """
    if not dataset_info.get("creator_scheme") \
            or not dataset_info.get("creator_id"):
        return dict.fromkeys(CREATOR_KEYS)
    return {key: dataset_info[key] for key in CREATOR_KEYS}


def verified_signatures(dataset_info):
    """Return the signatures of a dataset as this server indexes them.

    Only signatures this server can verify are returned: the statement has
    to be about the UUID and the manifest of the dataset, and the token has
    to be one that an identity provider of this server accepts for the
    statement. A server must never list a signature because a client said
    so.

    :param dataset_info: dataset information as passed to register_dataset;
                         "signatures" maps names to signature records as
                         found in storage and may be missing
    :returns: list of dictionaries with the keys "name", "role", "scheme",
              "subject", "issuer", "signed_at" (timestamp), "readme_digest"
              (or None), "statement" and "token", ordered by time of signing
    """
    records = dataset_info.get("signatures")
    if not isinstance(records, dict):
        return []

    verified = []
    for name, record in records.items():
        try:
            record, claims = _verify_record(
                record, dataset_info["uuid"], dataset_info["manifest"])
            # Signatures are stored under a name derived from the token.
            if name != dtoolcore.signature.signature_name(record["token"]):
                raise ValidationError(
                    "The signature is not stored under the name of its "
                    "token")
        except Exception as e:
            logger.warning("Not indexing signature %s of %s: %s",
                           name, dataset_info.get("uri"), e)
            continue
        statement = record["statement"]
        verified.append({
            "name": name,
            "role": statement["role"],
            "scheme": statement["scheme"],
            "subject": statement["subject"],
            "issuer": record["issuer"],
            "signed_at": float(claims["iat"]),
            "readme_digest": statement.get("readme_digest"),
            "statement": statement,
            "token": record["token"],
        })
    return sorted(verified, key=lambda s: (s["signed_at"], s["name"]))


def signature_summaries(signatures):
    """Return what dataset summaries tell about verified signatures."""
    return [
        {key: signature[key] for key in SIGNATURE_SUMMARY_KEYS}
        for signature in signatures
    ]


def signature_objs(signatures):
    """Return verified signatures as rows of the signature SQL table."""
    return [
        Signature(
            name=signature["name"],
            role=signature["role"],
            scheme=signature["scheme"],
            subject=signature["subject"],
            issuer=signature["issuer"],
            signed_at=_naive_utc_from_timestamp(signature["signed_at"]),
            readme_digest=signature["readme_digest"],
            statement=json.dumps(signature["statement"], sort_keys=True),
            token=signature["token"],
        )
        for signature in signatures
    ]


#############################################################################
# Listing
#############################################################################

def _dataset_obj(uri):
    dataset = Dataset.query.filter_by(uri=uri).first()
    if dataset is None:
        raise UnknownURIError()
    return dataset


def _readme_digest(uri):
    """Return the digest of the README of a dataset as indexed, or None."""
    try:
        readme = current_app.retrieve.get_readme(uri)
    except Exception as e:
        logger.warning("Could not retrieve the README of %s: %s", uri, e)
        return None
    return dtoolcore.signature.readme_digest(readme)


def _signature_dict(signature, current_readme_digest):
    readme_changed = None
    if signature.readme_digest is not None \
            and current_readme_digest is not None:
        readme_changed = signature.readme_digest != current_readme_digest
    return dict(
        signature.as_dict(),
        readme_changed=readme_changed,
        statement=json.loads(signature.statement),
        token=signature.token,
    )


def get_signatures(uri):
    """Return the named creator and the verified signatures of a dataset.

    ``readme_changed`` of a signature tells whether the README differs from
    the one the signer saw; it is None if the signature did not record it.

    :returns: dictionary with the keys "uri", "uuid", "creator_scheme",
              "creator_id" and "signatures"
    :raises: UnknownURIError if the dataset is not registered
    """
    dataset = _dataset_obj(uri)
    current_readme_digest = None
    if any(s.readme_digest is not None for s in dataset.signatures):
        current_readme_digest = _readme_digest(uri)
    return {
        "uri": dataset.uri,
        "uuid": dataset.uuid,
        "creator_scheme": dataset.creator_scheme,
        "creator_id": dataset.creator_id,
        "signatures": [
            _signature_dict(signature, current_readme_digest)
            for signature in dataset.signatures
        ],
    }


def _get_signature(uri, name):
    for signature in get_signatures(uri)["signatures"]:
        if signature["name"] == name:
            return signature
    return None


#############################################################################
# Signing
#############################################################################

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


def statement_for_uri(uri, identity, role=ROLE_CREATOR):
    """Return the statement an identity signs to vouch for a dataset.

    The statement is about the dataset in storage: its UUID, its content
    and the README as it is now. The nonce the token of the signature has
    to carry is ``dtoolcore.signature.statement_nonce`` of the statement.

    :param identity: dictionary with the keys "scheme" and "id"
    :raises: UnknownURIError if the dataset is not registered;
             ValidationError if the role or the identity is not valid or the
             dataset could not be read from storage
    """
    _dataset_obj(uri)
    if role not in ROLES:
        raise ValidationError("Unknown role: {}".format(role))
    if not identity:
        raise ValidationError("No identity to sign with")
    dataset = _load(uri)
    try:
        return dataset.signature_statement(
            identity.get("scheme"), identity.get("id"), role=role)
    except dtoolcore.DtoolCoreValueError as e:
        raise ValidationError(str(e))


def may_sign(username, identity, uri, role=ROLE_CREATOR):
    """Return True if the user may sign the dataset in the role.

    As "creator": if the dataset names a creator, only the user who holds
    that identity; if it names none, only the user who uploaded the
    dataset. Nobody signs for somebody else, administrators included.

    :param identity: identity of the user, dictionary with the keys
                     "scheme" and "id", or None
    :raises: UnknownURIError if the dataset is not registered
    """
    dataset = _dataset_obj(uri)
    if role != ROLE_CREATOR:
        return False
    if not identity or not identity.get("id"):
        return False
    if dataset.creator_id:
        return identity["id"] == dataset.creator_id
    return dataset.uploaded_by is not None \
        and dataset.uploaded_by == username


def store_signature(uri, statement, issuer, token):
    """Verify a signature of a dataset, write it to storage and index it.

    The token is the authorization: only the holder of an identity can
    obtain a token that an accepted issuer signed for that identity and
    for this statement.

    :param statement: statement that was signed, see
                      :func:`statement_for_uri`
    :param issuer: who signed the token
    :param token: compact JSON Web Signature carrying the nonce of the
                  statement
    :returns: the signature as indexed, see :func:`get_signatures`
    :raises: UnknownURIError if the dataset is not registered;
             ValidationError if the signature is not valid for the dataset
             or could not be written to storage
    """
    _dataset_obj(uri)
    dataset = _load(uri)
    record, _ = _verify_record(
        {"statement": statement, "issuer": issuer, "token": token},
        dataset.uuid, dataset._manifest)

    try:
        name = dataset.put_signature(
            record["statement"], record["issuer"], record["token"])
    except Exception as e:
        raise ValidationError(
            "Could not add the signature to dataset {} in storage: "
            "{}".format(uri, e))

    _reindex(dataset)
    signature = _get_signature(uri, name)
    if signature is None:
        raise ValidationError(
            "The signature of dataset {} could not be indexed".format(uri))
    logger.info("%s signed %s as %s, vouched for by %s",
                signature["subject"], uri, signature["role"],
                signature["issuer"])
    return signature


def sign_by_server(uri, identity=None, username=None):
    """Sign a dataset as its creator with the signature of this server.

    The server vouches for the login of the user: it signs that the user,
    who proved to hold the identity when logging in, made the statement.

    :param identity: identity of the user (default: of the user of the
                     current request)
    :param username: name of the user (default: of the current request)
    :returns: the signature as indexed, see :func:`get_signatures`
    :raises: UnknownURIError if the dataset is not registered;
             AuthorizationError if the user has no identity or may not sign
             (see :func:`may_sign`); ValidationError if this server cannot
             sign
    """
    _dataset_obj(uri)
    if identity is None:
        identity = current_identity()
    if username is None:
        username = _current_username()
    if identity is None or not may_sign(username, identity, uri):
        raise AuthorizationError()

    statement = statement_for_uri(uri, identity)
    nonce = dtoolcore.signature.statement_nonce(statement)
    for provider in _providers():
        token = provider.sign(identity, nonce)
        if token:
            return store_signature(
                uri, statement, _token_issuer(token), token)
    raise ValidationError("This server cannot sign")


def _token_issuer(token):
    """Return who a token names as its issuer, without verifying it."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return claims["iss"]
    except Exception:
        raise ValidationError("Not the token of a signature")


def signing_url(uri, return_url=None):
    """Return where the user signs with the identity provider, or None."""
    for provider in _providers():
        url = provider.signing_url(uri, return_url=return_url)
        if url:
            return url
    return None


def sign_for_uploader(uri):
    """Sign a dataset for the user who just uploaded it, if it names them.

    Called after a user has uploaded a dataset through this server. The
    server signs without being asked only if the dataset names a creator
    and the user logged in with exactly that identity, and the dataset has
    no signature of that identity yet. A dataset that names nobody is not
    signed here: its uploader signs it by asking to (see :func:`may_sign`).
    Never raises: the upload has succeeded.

    :returns: the signature as indexed, for the caller to tell the user
              about it, or None if nothing was done
    """
    try:
        identity = current_identity()
        if identity is None:
            return None
        dataset = _dataset_obj(uri)
        if not dataset.creator_id or dataset.creator_id != identity["id"]:
            return None
        for signature in dataset.signatures:
            if signature.role == ROLE_CREATOR \
                    and signature.subject == identity["id"]:
                return None
        return sign_by_server(uri, identity, _current_username())
    except Exception as e:
        sql_db.session.rollback()
        logger.warning("Could not sign %s for its uploader: %s", uri, e)
        return None
