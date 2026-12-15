CHANGELOG
=========

This project uses `semantic versioning <http://semver.org/>`_.
This change log uses principles from `keep a changelog <http://keepachangelog.com/>`_.

[Unreleased]
------------

Upgrading: run ``flask db migrate`` and ``flask db upgrade`` to add the
``creator_scheme`` and ``creator_id`` columns to the dataset table and the
new ``signature`` table to the SQL database (see Added), and re-index the
base URIs (``flask base_uri index``) to pick up named creators and
signatures of datasets that are already registered.

Added
^^^^^

- Named creator of a dataset. A dataset can name the identity of its creator
  in its administrative metadata (``creator_scheme``, ``creator_id``, e.g.
  an ORCID iD). This is a claim made before the dataset was frozen; dserver
  indexes it as it is (new columns of the dataset table) and returns it
  with datasets
- Signatures of datasets (see ``dtoolcore.signature``): write-once records
  next to a frozen dataset, in which the holder of an identity vouches for
  the dataset with a token signed by an identity provider or by a server.
  Any number of people can sign a dataset; signing never changes its
  administrative metadata. dserver indexes the signatures of a dataset when
  it is registered (new ``signature`` table, one row per signature and
  registered dataset) and returns them with datasets (``signatures``),
  without statement and token
- A signature is only indexed if the server can verify it against the UUID
  and the manifest of the dataset as registered: registering a dataset that
  carries a signature, or sending one along, does not make it signed, and a
  dataset with the UUID of a signed one but other content is not listed as
  signed
- ``GET /signatures/<uri>`` returns the named creator and the verified
  signatures of a dataset with their statements and tokens.
  ``readme_changed`` tells whether the README has changed since signing;
  the README stays editable and a signature stays listed when it changes
- ``POST /signatures/<uri>`` adds a signature obtained elsewhere: the server
  verifies it, writes it to the dataset in storage and indexes it
- ``POST /signatures/<uri>/request`` signs a dataset with the identity the
  user logged in with. The answer either holds a ``signing_url`` to open in
  a web browser, where the identity provider signs, or the ``signature`` of
  the server vouching for the login. As ``creator`` signs who the dataset
  names as its creator or, if it names nobody, who uploaded it;
  administrators are no exception
- ``IdentityProviderABC``: optional interface of extensions that know who
  the users are (token generators). It tells the core which identity a
  token was issued for, verifies and signs the tokens of signatures, and
  provides the keys to verify them with
- ``GET /identity/keys`` publishes those keys as a JSON Web Key Set, without
  authentication; ``GET /identity/me`` returns the identity of the user and
  how they can sign (``signing_methods``)
- ``dservercore.signatures``: ``store_signature``, ``statement_for_uri``,
  ``may_sign``, ``sign_by_server`` and ``sign_for_uploader`` (the server
  signs for the user who just uploaded a dataset, if the dataset names the
  identity they logged in with as its creator) for plugins that handle
  logins and uploads

[0.23.2] - 2026-11-30
---------------------

Fixed
^^^^^

- ``flask base_uri index`` stopped at the first dataset whose registration
  raised an error other than a validation error (e.g. a search plugin
  failing to store it), after enumerating the whole base URI. Such datasets
  are now reported and skipped, and the others are registered. The command
  ends with a summary (``Registered N datasets, M failed``) and exits with
  status 1 if any dataset failed

[0.23.1] - 2026-11-29
---------------------

Fixed
^^^^^

- Re-registering a dataset (e.g. ``flask base_uri index``, which
  re-registers every dataset of a base URI) no longer erases its
  ``uploaded_by`` and ``uploaded_at``: the provenance of the original
  registration is kept. A dataset registered without an authenticated user
  takes the uploader of the first authenticated registration

[0.23.0] - 2026-11-30
---------------------

Upgrading: run ``flask db migrate`` and ``flask db upgrade`` to add the new
columns to the SQL database (see Changed), and make sure all token issuers
set the ``aud`` and ``iss`` claims (or disable the checks).

Changed
^^^^^^^

- **Breaking:** tokens must have audience (``aud``) and issuer (``iss``)
  ``dserver``; other tokens are rejected with 422. This rejects tokens signed
  with the same key for another purpose. Configure with
  ``JWT_DECODE_AUDIENCE`` / ``JWT_DECODE_ISSUER``; an empty (or blank) value
  disables the respective check. Tokens from ``flask user token`` carry the
  configured claims, as do tokens from the dserver token generator plugins
  (OAuth2, LDAP). The standalone ``token-generator-ldap`` must be updated, or
  the checks disabled; other token issuers must add the claims. See
  "Audience and issuer of JSON Web Tokens" in the README
- **Breaking:** dropped support for Python 3.7, 3.8 and 3.9; the minimum is
  now Python 3.10 (tested up to 3.14)
- **Breaking:** the SQL schema changed and needs a database migration: new
  columns ``user.display_name``, ``dataset.uploaded_by`` and
  ``dataset.uploaded_at``; ``base_uri.base_uri`` and ``dataset.uri`` are
  widened from 255 to 1024 characters
- Annotation values in ``/annotations`` responses may be any JSON value, not
  only strings
- Supports Flask 3 (removed the ``flask<3`` upper bound) and marshmallow 4
- Requires ``flask-jwt-extended>=4.7.0``
- Build backend changed from ``setuptools``/``setuptools_scm`` to
  ``hatchling``/``hatch-vcs``; the version is still derived from git tags

Added
^^^^^

- Health check endpoint ``GET /config/health`` for container orchestration
  (does not require authorization)
- Routes to modify dataset tags, annotations and README, written to the
  search and retrieve databases and to the dataset in storage; they require
  register permission on the dataset's base URI:

  - ``PUT /tags/<uri>`` - replace all tags
  - ``POST /tags/<uri>/<tag>`` - add a tag
  - ``DELETE /tags/<uri>/<tag>`` - remove a tag
  - ``PUT /annotations/<uri>`` - replace all annotations
  - ``PUT /annotations/<uri>/<name>`` - set one annotation
  - ``DELETE /annotations/<uri>/<name>`` - delete one annotation
  - ``PUT /readmes/<uri>`` - replace the README

  Updating the databases needs search and retrieve plugins that implement
  ``set_tags``, ``set_annotations`` and ``set_readme`` (not yet in
  ``dserver-search-plugin-mongo`` / ``dserver-retrieve-plugin-mongo`` 0.4.2);
  with older plugins only the dataset in storage is updated
- User management routes (admin only):

  - ``PATCH /users/<username>`` - update ``is_admin`` and/or ``display_name``
  - ``POST`` / ``DELETE /users/<username>/search/<base_uri>`` - grant / revoke
    search permission
  - ``POST`` / ``DELETE /users/<username>/register/<base_uri>`` - grant /
    revoke register permission

- Optional ``display_name`` for users, returned with user information, set
  through ``PUT`` / ``PATCH /users/<username>`` or by the user through
  ``PATCH /me``
- Datasets record the authenticated user who registered them
  (``uploaded_by``) and when (``uploaded_at``); clients cannot set these.
  Registrations outside an authenticated request (CLI, indexer) leave
  ``uploaded_by`` empty
- ``uploaded_by`` search filter (needs search plugin support) and
  ``uploaders``, ``datasets_per_uploader`` and ``size_in_bytes_per_uploader``
  in user summaries

Removed
^^^^^^^

- Unused ``flask-pymongo`` dependency
- ``JSONIFY_PRETTYPRINT_REGULAR`` config key (no longer used by Flask 3)

Fixed
^^^^^

- Searching by ``uuids`` found no datasets
- ``GET /users`` now lists each user's search and register permissions
- User summaries no longer fail for datasets without ``size_in_bytes``
- OpenAPI documentation of the 401 response of ``GET /tags/<uri>`` and
  ``GET /manifests/<uri>``
- ``myst-parser==4.0.0`` pin in the docs requirements relaxed to
  ``myst-parser>=5.0``

[0.22.0]
------------

Changed
^^^^^^^

- ``pkg_resources`` has been deprecated with Python 3.12. Replaced use of ``pkg_resources.iter_entry_points`` with ``importlib.metadata.entry_points`` for >= Python 3.8
- Added configuration option ``DISABLE_JWT_AUTHORISATION`` to disable JWT authorisation for testing purposes or for running locally
- Added configuration option ``DEFAULT_USER`` to specify the default user identity used when JWT authorisation is disabled

[0.21.0]
--------

Added
^^^^^

- return dataset size and item number in dataset schemas
- yield size in bytes information with user-wise summary

[0.20.2]
--------

Added
^^^^^

- Automated github release
- Zenodo integration
- Trusted publishing on PyPI

[0.20.1]
--------

Changed
^^^^^^^

- Changed URLs from ``livMatS`` prefix to ``jic-dtool`` prefix.

[0.20.0]
--------

Changed
^^^^^^^

- Renamed from ``dtool-lookup-server`` to ``dservercore``

[0.19.0] - 2024-06-12
---------------------

Added
^^^^^

- Sorting mechanism in analogy to ``flask_smorest``'s Pagination mechanism
- Deletion, put, and patch routes
- ``/tags`` tag retrieval route

Changed
^^^^^^^

- All routes refactored to adhere to a few simple REST API conventions from "Mark Masse, REST API Design Rulebook, O'Reilly Media, Inc., 2011", namely
   - Forward slash separator indicates hierarchical relationship,
     and URI path conveys the REST API's resource model,
     e.g. ``/users/test-user``, ``/base-uris/smb/test-share``, ``/uris/s3/test-bucket/aad1c62b-b184-422b-841e-ac68eda26fe7``
   - Hyphens used to improve readability and underscores avoided in URIs,
     e.g. ``/base-uris`` instead of ``/base_uris``
   - Plural nouns are used for collections, e.g. ``/users``, ``/base-uris``
   - Singular nouns are used for specific documents, e.g. ``/users/test-user/summary``
   - Query component of a URI used to filter collections, e.g. ``/uris?creator_usernames=test-user&free_text=apple``
   - Query component of URI used to paginate and sort collections , e.g. ``/users?page=2&page_size=5&sort=is_admin,-username``
- use HTTP methods GET, PUT, DELETE for managing resources in the sense of https://developer.mozilla.org/en-US/docs/Web/HTTP/Methods:
   - GET retrieves a resource, e.g. GET ``/users/test-user``
   - PUT registers a resource or replaces an existing resource and behaves idempotent,
     e.g. PUT ``/users/test-user`` will create the user ``test-user`` or replace them if already existing
   - DELETE removes a resource from dserver
- use HTTP response codes to transparently indicate errors in the sense of https://developer.mozilla.org/en-US/docs/Web/HTTP/Status, e.g.
   - 200 OK, Request succeeded, e.g. used by
      - GET to indicate the resource has been fetched and transmitted,
      - PUT to indicate an existing resource has been updated successfully,
      - DELETE to indicate successful removal of a resource
   - 201 Created, The request succeeded, and a new resource was created as a result,
     e.g. used by PUT if the resource had not existed before the request and has been newly created
   - 400 Bad Request, e.g. a dataset to be registered is not valid.
   - 401 Unauthorized, semantically this response means "unauthenticated",
     e.g. user needs to authenticate to access the resource.
   - 403 Forbidden, client does not have access rights to the content,
     e.g. user is authenticated and known to the server, but lacks admin rights to access the specified resource
   - 404 Not Found, server cannot find the requested resource,
     e.g. user is authenticated and has permissions to search a specific base URI, but no dataset entry exists for the requested URI

Deprecated
^^^^^^^^^^


Removed
^^^^^^^


Fixed
^^^^^


Security
^^^^^^^^


[0.18.0] - 2023-08-13
---------------------


Added
^^^^^

- Integrated openapi
- Pagination for all listing endpoints
- Defined schemas for endpoint arguments
- Missing and improved docstrings for endpoints
- Replaces get_json() uses for the use of request's arguments
- Flask CLI commands for inspecting app configuration
- ``/config/versions`` route
- Entrypoints ``extensions``, ``search``, ``retrieve`` for plugins
- Abstract base classes for plugins
- Plugins provied a metho ``get_config_secrets_to_obfuscate`` that tells the core app which configuration parameters are not to be reported clear text
- Sample ``wsgi.py`` script for wrapping Flask app and dumping all HTTP requests and responses

Changed
^^^^^^^

- The frozen_at and created_at fields for /dataset/register endpoint are string representation of the floating point
  value. Previously the application was permissive and accepted any integer, float or string type. The type sanitation
  shall happen in the API client.
- When registering a dataset the readme should now be provided as a string
  (text) rather than as a dictionary of key value entries
- The ``/config/info`` route now provides a dump of the actual Flask app config
- Expose ``X-Pagination`` headers per default.


Removed
^^^^^^^

- ``plugins`` entrypoint



[0.17.2] - 2021-05-17
---------------------

Fixed
^^^^^

- Made code compatible with flask-jwt-extended version 4 API
  https://github.com/jic-dtool/dservercore/issues/19
- Resolve SQLAlchemy warnings about conflicting relationships
  https://github.com/jic-dtool/dservercore/issues/20
- Resolve SQLAlchemy warning about cartesian product



[0.17.1] - 2021-05-12
---------------------

Fixed
^^^^^

- Fixed version of flask-jwt-extended to be less than 4 to fix
  https://github.com/jic-dtool/dservercore/issues/19


[0.17.0] - 2021-03-15
---------------------

Improved user management.

Added
^^^^^

- Added ``flask user delete`` CLI command
- Added ``flask user update`` CLI command
- Added ``dtool_lookup_server.utils.delete_users`` helper function
- Added ``dtool_lookup_server.utils.update_users`` helper function


[0.16.0] - 2020-11-23
---------------------

Changed
^^^^^^^

- Moved ``iter_datasets_in_base_uri`` from ``dtool_lookup_server.utils`` to ``dtoolcore``

Fixed
^^^^^

- Fixed issues registering datasets with "too much" metadata, resulting in datasets
  information JSON documents that were too large for the mongo database. These datasets
  are now ignored. See
  `issue 16 <https://github.com/jic-dtool/dservercore/issues/16>`_
  for more information:



[0.15.0] - 2020-10-15
---------------------

This release makes it possible to create plugins to the dtool-lookup-server!

Many thanks to `Johannes L. H�rmann <https://github.com/jotelha>`_ and `Lars
Pastewka <https://github.com/pastewka>`_ for bug reports, design discussions
and code contributions.

Added
^^^^^

- Added hook to allow the loading of plugins. Scaffold code for implementing a
  plugin can be found in
  https://github.com/livMatS/dtool-lookup-server-plugin-scaffolding.
  For examples of actual plugins see:
  https://github.com/livMatS/dserver-dependency-graph-plugin
  and
  https://github.com/livMatS/dtool-lookup-server-plugin-scaffolding
- Added /config route; see
  https://github.com/jic-dtool/dservercore/pull/6
- Added ability to filter searches by UUID by supplying ``uuids`` keyword and list of
  UUIDs of interest to a query submitted to the /dataset/search route; see
  https://github.com/jic-dtool/dservercore/pull/8
- Added dtool_lookup_server.utils.preprocess_query_base_uris helper function; see
  https://github.com/jic-dtool/dservercore/pull/7 and
  https://github.com/jic-dtool/dservercore/issues/10

Fixed
^^^^^

- Fixed timestamps returned form /dataset/search route; they are now returned
  as floats rather than as strings; see
  https://github.com/jic-dtool/dservercore/issues/3
- Fixed defect in ``flask user token`` CLI command when using python3; see
  https://github.com/jic-dtool/dservercore/pull/5


[0.14.1] - 2020-04-02
---------------------

Fixed
^^^^^

- Made /dataset/summary route able to cope with individual datasets in the
  mongo database missing the tags key


[0.14.0] - 2020-04-01
---------------------

Added
^^^^^

- Added "tags" and "datasets_per_tag" keys to JSON response from
  /dataset/summary route
- Added ability to filter/search based on tags


Changed
^^^^^^^

- Registering a dataset now requires a key for ``tags`` in the JSON
  content


[0.13.0] - 2020-03-10
---------------------

Added
^^^^^

- Added /dataset/annotations route to which one can POST a URI and get back the
  associated dataset annotations


Changed
^^^^^^^

- Registering a dataset now requires a key for ``annotations`` in the JSON
  content
- The /dataset/search route no longer returns manifest and readme in the body
  of the JSON response. These will now have to be retrieved using the
  /dataset/manifest and /dataset/readme routes respectively. This change was
  implemented to overcome the slow response time when accessing many (>1000)
  datasets using the /dataset/search route. 

Fixed
^^^^^

- Made registration of datasets more tolerant to type of frozen_at in
  admin_metadata, now accepts value as a string


[0.12.0] - 2020-02-27
---------------------

Added
^^^^^

- Added /dataset/manifest route to which one can POST a URI and get back the
  associated dataset manifest
- Added /dataset/readme route to which one can POST a URI and get back the
  associated dataset readme


[0.11.0] - 2019-07-08
---------------------

Added
^^^^^

- Ability to log request headers in debug mode


[0.10.0] - 2019-06-14
---------------------

Changed
^^^^^^^

- Added logic to config.Config that ignores ``JWT_PRIVATE_KEY_FILE`` and
  ``JWT_PUBLIC_KEY_FILE`` if ``JWT_PUBLIC_KEY`` is set in the environment.
  This makes it easier to configure the ``dtool-lookup-server`` to make use
  of tokens generated from another server. In other words where the private
  key file is maintained in a different service.


[0.9.0] - 2019-06-06
--------------------

Changed
^^^^^^^

- Improved the JSON query format when sending POST requests to the
  /dataset/search route


[0.8.0] - 2019-06-03
--------------------

Added
^^^^^

- Added "/dataset/summary" route with summary information about the datasets
  accessible to a user
- Added the manifest structural metadata to the MongoDB


[0.7.1] - 2019-05-09
--------------------

- Made "/dataset/register" route more robust when "created_at" is a
  string as opposed to a floating point value


[0.7.0] - 2019-05-09
--------------------

Added
^^^^^

- Added ``frozen_at`` column to admin metadata stored in SQL table
- Added ``created_at`` column to admin metadata stored in SQL table
- Added Ansible provisioning script to git repository


Changed
^^^^^^^

- ``dtool_lookup_server.utils.dataset_info_is_valid()`` helper function now
  returns false if "frozen_at" is missing.


Fixed
^^^^^

- Made /dataset/register route more robust if base URI has not been registered



[0.6.0] - 2019-05-02
--------------------

Added
^^^^^

- Added support for Cross Origin Resource Sharing (CORS), making cross-origin
  AJAX possible
- Added ``creator_username`` column to admin metadata stored in SQL table


Changed
^^^^^^^

- ``dtool_lookup_server.utils.dataset_info_is_valid()`` helper function now
  return s false if "creator_username" is missing.
 

[0.5.0] - 2019-04-01
--------------------

Added authentication and authorization!

Added
^^^^^

New and replacement routes.

- /admin/base_uri/list
- /admin/base_uri/register
- /dataset/list
- /dataset/lookup/<uuid>
- /dataset/register
- /dataset/search
- /admin/permission/info
- /admin/permission/update_on_base_uri
- /user/info/<username>
- /admin/user/list
- /admin/user/register

Flask CLI utilities for managing dserver.

- ``flask base_uri add``
- ``flask base_uri index``
- ``flask base_uri list``
- ``flask user add``
- ``flask user list``
- ``flask user register_permission``
- ``flask user search_permission``
- ``flask user token``

Removed
^^^^^^^

All previous routes.

- /register_dataset route
- /lookup_datasets route
- /search_for_datasets route


[0.4.0] - 2018-08-09
--------------------

Added
^^^^^

- Add ability to update a record
- Add inclusion of descriptive metadata from README to mass_registration.py
  script
- Add entire document wild card search indexing


[0.3.0] - 2018-03-06
--------------------

Added
^^^^^

- Ability to mass register datasets from a base URI


[0.2.0] - 2018-03-06
--------------------

Added
^^^^^

- Ability to search for datasets


[0.1.0] - 2018-03-02
--------------------

Initial release

Added
^^^^^

- Ability to view the number of registered datasets
- Ability to register a dataset
- Ability to access the copies of a dataset associated with a UUID
