"""flask base_uri index: a dataset that fails must not stop the others."""

import dtoolcore
import dtoolcore.utils

# The flask commands are entry points of the flask CLI, not of the app.
from dservercore.cli import base_uri_cli


def create_datasets(base_dir, names):
    for name in names:
        with dtoolcore.DataSetCreator(name, base_dir) as creator:
            fpath = creator.prepare_staging_abspath_promise("item.txt")
            with open(fpath, "w") as fh:
                fh.write(name)


def test_index_continues_after_a_failing_dataset(tmp_cli_runner, monkeypatch, tmp_path):  # NOQA
    import dservercore.cli
    from dservercore.sql_models import Dataset

    register_dataset = dservercore.cli.register_dataset

    def failing_register_dataset(dataset_info):
        if dataset_info["name"] == "broken":
            # E.g. bson.errors.InvalidDocument from a search plugin
            raise RuntimeError("cannot encode object")
        return register_dataset(dataset_info)

    monkeypatch.setattr(
        dservercore.cli, "register_dataset", failing_register_dataset)

    create_datasets(str(tmp_path), ["apple", "broken", "cherry"])
    base_uri = dtoolcore.utils.sanitise_uri(str(tmp_path))

    r = tmp_cli_runner.invoke(base_uri_cli, ["add", base_uri])
    assert r.exit_code == 0, r.output

    r = tmp_cli_runner.invoke(base_uri_cli, ["index", base_uri])

    assert r.exit_code == 1, r.output
    assert "Failed to register: broken" in r.output
    assert "RuntimeError: cannot encode object" in r.output
    assert "Registered 2 datasets, 1 failed" in r.output
    assert sorted(ds.name for ds in Dataset.query.all()) == ["apple", "cherry"]


def test_index_exits_zero_when_all_registered(tmp_cli_runner, tmp_path):  # NOQA
    create_datasets(str(tmp_path), ["apple", "cherry"])
    base_uri = dtoolcore.utils.sanitise_uri(str(tmp_path))

    r = tmp_cli_runner.invoke(base_uri_cli, ["add", base_uri])
    assert r.exit_code == 0, r.output

    r = tmp_cli_runner.invoke(base_uri_cli, ["index", base_uri])

    assert r.exit_code == 0, r.output
    assert "Registered 2 datasets, 0 failed" in r.output
