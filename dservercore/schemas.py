"""marshmallow schema for (de-) serialization and validation"""
from marshmallow import Schema
from marshmallow.fields import (
    String,
    UUID,
    Dict,
    List,
    Boolean,
    Integer,
    Nested,
    Float,
    Raw
)


class UUIDString(UUID):
    """UUID-validated field that deserializes to a lowercase string.

    Dataset UUIDs are stored as strings (in SQL and in the Mongo search
    and retrieve indexes). The plain marshmallow UUID field deserializes
    to uuid.UUID objects, which pymongo encodes as BSON Binary - those
    never match the stored strings, silently breaking UUID queries.
    """

    def _deserialize(self, value, attr, data, **kwargs):
        return str(super()._deserialize(value, attr, data, **kwargs))


class HealthSchema(Schema):
    status = String()


class ConfigSchema(Schema):
    config = Dict(keys=String(), values=Raw())


class VersionSchema(Schema):
    versions = Dict(keys=String(), values=String())


class ItemSchema(Schema):
    hash = String()
    relpath = String()
    size_in_bytes = Integer()
    utc_timestamp = Float()


class ReadmeSchema(Schema):
    readme = String()


class ReadmeRequestSchema(Schema):
    readme = String(required=True)


class ManifestSchema(Schema):
    items = Dict(keys=String, values=Nested(ItemSchema))
    hash_function = String()
    dtoolcore_version = String()


# Define a schema for the response
class AnnotationSchema(Schema):
    annotations = Dict(keys=String(), values=Raw())


class SingleAnnotationSchema(Schema):
    value = Raw()


class TagSchema(Schema):
    tags = List(String())


class RegisterDatasetSchema(Schema):
    uuid = UUIDString()
    base_uri = String()
    uri = String()
    # dtoolcore_version should be included when storing (based on current version) but not required on the request
    name = String()
    type = String()
    readme = String()
    manifest = Nested(ManifestSchema)
    creator_username = String()
    frozen_at = String()
    created_at = String()
    annotations = Dict()
    tags = List(String)
    number_of_items = Integer()
    size_in_bytes = Integer()
    # Creator the dataset names (a claim) and the signature records found
    # in storage, by name (dtoolcore.signature). A signature is only indexed
    # if the server can verify it.
    creator_scheme = String(allow_none=True)
    creator_id = String(allow_none=True)
    signatures = Dict(keys=String(), values=Dict(), allow_none=True)


class SignatureRecordSchema(Schema):
    """Signature as stored with a dataset (dtoolcore.signature)."""
    # What is signed: version, role, uuid, content_digest, scheme, subject
    # and, optionally, readme_digest.
    statement = Dict(keys=String(), values=Raw())
    # Who signed the token.
    issuer = String()
    # Compact JSON Web Signature carrying the nonce of the statement.
    token = String()


class SignatureSummarySchema(Schema):
    """Verified signature of a dataset, without statement and token."""
    name = String()
    role = String()
    scheme = String()
    subject = String()
    issuer = String()
    signed_at = Float()


class SignatureSchema(SignatureSummarySchema):
    """Verified signature of a dataset."""
    # Whether the README differs from the one the signer saw; null if the
    # signature did not record it.
    readme_changed = Boolean(allow_none=True)
    statement = Dict(keys=String(), values=Raw())
    token = String()


class SignaturesSchema(Schema):
    """Named creator (a claim) and verified signatures of a dataset."""
    uri = String()
    uuid = String()
    creator_scheme = String(allow_none=True)
    creator_id = String(allow_none=True)
    signatures = List(Nested(SignatureSchema))


class SignatureRequestSchema(Schema):
    # "server": this server vouches for the login of the user;
    # "provider": the identity provider signs (in a web browser);
    # unset: the provider if it signs tokens, else the server.
    method = String(allow_none=True)
    # Where to send the web browser after signing with the provider.
    return_url = String(allow_none=True)
    # What the user vouches for being: "creator".
    role = String(allow_none=True)


class SignatureRequestResponseSchema(Schema):
    # Set if the user has to sign in a web browser.
    signing_url = String(allow_none=True)
    # Set if the server signed.
    signature = Nested(SignatureSchema, allow_none=True)


class IdentitySchema(Schema):
    """Identity of the authenticated user."""
    scheme = String(allow_none=True)
    id = String(allow_none=True)
    # How this user can sign a dataset.
    signing_methods = List(String())


class JWKSSchema(Schema):
    keys = List(Dict(keys=String(), values=Raw()))


class SearchDatasetSchema(Schema):
    free_text = String()
    creator_usernames = List(String)
    base_uris = List(String)
    uuids = List(UUIDString)
    tags = List(String)
    uploaded_by = List(String)


class SummarySchema(Schema):
    number_of_datasets = Integer()
    total_size_in_bytes = Integer()
    creator_usernames = List(String)
    base_uris = List(String)
    datasets_per_creator = Dict(keys=String, values=Integer)
    size_in_bytes_per_creator = Dict(keys=String, values=Integer)
    datasets_per_base_uri = Dict(keys=String, values=Integer)
    size_in_bytes_per_base_uri = Dict(keys=String, values=Integer)
    tags = List(String)
    datasets_per_tag = Dict(keys=String, values=Integer)
    size_in_bytes_per_tag = Dict(keys=String, values=Integer)
    uploaders = List(String)
    datasets_per_uploader = Dict(keys=String, values=Integer)
    size_in_bytes_per_uploader = Dict(keys=String, values=Integer)


class MeUpdateSchema(Schema):
    """Schema for updating the current user's profile (PATCH /me)."""
    display_name = String(load_default=None, allow_none=True)