# SPDX-License-Identifier: Apache-2.0
"""P2.11: sys.access (model permissions + record rules), field groups, RPC visibility."""

import pytest

from modora import api, fields, models
from modora.addons.base.models import MODELS as BASE_MODELS
from modora.exceptions import AccessError, ValidationError
from modora.orm import SUPERUSER_ID, Environment
from modora.tests import assert_query_count


class Note(models.Model):
    _name = "test.note"
    _description = "Note"

    name = fields.Char(required=True)
    secret = fields.Char(groups="base.group_manager")
    public = fields.Boolean()

    def action_archive(self):
        return True

    @api.private
    def action_internal(self):
        return True

    def _helper(self):
        return True


class Remark(models.Model):
    _name = "test.remark"
    _description = "Remark"

    note_id = fields.Many2one("test.note", required=True, ondelete="cascade")
    public = fields.Boolean(related="note_id.public", store=True)


@pytest.fixture
def aenv(make_registry):
    registry = make_registry(*BASE_MODELS, Note, Remark)
    cr = registry.cursor()
    try:
        root = Environment(cr, SUPERUSER_ID, {}, su=True)
        # the root user (id 1) owns what root creates; the base data will create it (PLAN P4.2)
        assert root["auth.user"].create({"name": "Root", "login": "__root__"}).id == SUPERUSER_ID
        users_group, managers = root["auth.group"].create([{"name": "Users"}, {"name": "Managers"}])
        root["sys.external_id"].create(
            [
                {
                    "module": "base",
                    "name": "group_user",
                    "model": "auth.group",
                    "res_id": users_group.id,
                },
                {
                    "module": "base",
                    "name": "group_manager",
                    "model": "auth.group",
                    "res_id": managers.id,
                },
            ]
        )
        ann, ben, cleo = root["auth.user"].create(
            [
                {"name": "Ann", "login": "ann", "group_ids": [users_group.id]},
                {"name": "Ben", "login": "ben", "group_ids": [users_group.id, managers.id]},
                {"name": "Cleo", "login": "cleo"},  # in no group
            ]
        )
        root["sys.access"].create(
            [
                # users: read everything, create and write their own notes
                {
                    "name": "notes read",
                    "model": "test.note",
                    "group_id": users_group.id,
                    "operations": "r",
                },
                {
                    "name": "own notes",
                    "model": "test.note",
                    "group_id": users_group.id,
                    "operations": "cu",
                    "domain": "[('create_uid', '=', user.id)]",
                },
                # managers: everything
                {
                    "name": "notes manager",
                    "model": "test.note",
                    "group_id": managers.id,
                    "operations": "crud",
                },
                # everyone (no group): public notes are readable
                {
                    "name": "public notes",
                    "model": "test.note",
                    "operations": "r",
                    "domain": "[('public', '=', True)]",
                },
            ]
        )
        yield {
            "root": root,
            "ann": root(user=ann.id, su=False),
            "ben": root(user=ben.id, su=False),
            "cleo": root(user=cleo.id, su=False),
        }
    finally:
        cr.close()


def test_model_permission(aenv):
    ann, cleo = aenv["ann"], aenv["cleo"]
    note = ann["test.note"].create({"name": "Ann's note"})
    assert note.create_uid.id == ann.uid
    with pytest.raises(AccessError, match="not allowed to unlink"):
        note.unlink()
    with pytest.raises(AccessError, match="not allowed to create"):
        cleo["test.note"].create({"name": "nope"})
    with pytest.raises(AccessError, match="not allowed to read"):
        cleo["auth.user"].search([])  # no rule at all on auth.user for her


def test_record_rules(aenv):
    root, ann, ben, cleo = aenv["root"], aenv["ann"], aenv["ben"], aenv["cleo"]
    own = ann["test.note"].create({"name": "mine"})
    other = ben["test.note"].create({"name": "ben's", "public": True})
    hidden = ben["test.note"].create({"name": "ben's private"})
    # Ann reads every note (her read rule has no domain) but writes only hers
    assert ann["test.note"].search([]) == own | other | hidden
    own.write({"name": "mine, edited"})
    with pytest.raises(AccessError, match="not allowed to write"):
        other.with_env(ann).write({"name": "hijacked"})
    # Cleo only gets the global rule: public notes
    assert cleo["test.note"].search([]) == other.with_env(cleo)
    assert cleo["test.note"].search_count([]) == 1
    with pytest.raises(AccessError, match="not allowed to read"):
        hidden.with_env(cleo).name  # noqa: B018
    assert other.with_env(cleo).name == "ben's"
    # Ben is a manager: full access
    own.with_env(ben).unlink()
    assert not own.with_env(root).exists()
    # sudo bypasses everything
    assert hidden.with_env(cleo).sudo().name == "ben's private"


def test_a_record_is_checked_once_until_something_is_written(aenv):
    env, cleo = aenv["root"], aenv["cleo"]  # she sees the public notes
    notes = env["test.note"].create([{"name": f"Note {i}", "public": True} for i in range(3)])
    env.invalidate_all()
    mine = cleo["test.note"]
    mine._access_info("read")  # the rules are known
    with assert_query_count(env, 1):  # the rows come under the rule: nothing else to check
        found = mine.search_read([("public", "=", True)], ["name"])
        assert mine.browse([row["id"] for row in found]).read(["name", "display_name"])
        assert found and mine.browse(notes.ids).mapped("name")
    # what somebody may not see any more is noticed
    notes[0].public = False
    env.flush_all()
    with pytest.raises(AccessError):
        mine.browse(notes.ids).read(["name"])
    assert [row["name"] for row in mine.browse(notes[1:].ids).read(["name"])] == [
        "Note 1",
        "Note 2",
    ]


def test_mapped_checks_every_record(aenv):
    env, cleo = aenv["root"], aenv["cleo"]  # she sees the public notes
    notes = env["test.note"].create([{"name": f"Note {i}", "public": i != 1} for i in range(3)])
    env.flush_all()
    assert notes.mapped("name") == ["Note 0", "Note 1", "Note 2"]  # in the cache they share
    mine = cleo["test.note"]
    with pytest.raises(AccessError):
        mine.browse(notes.ids).mapped("name")
    assert mine.browse((notes[0] | notes[2]).ids).mapped("name") == ["Note 0", "Note 2"]
    with pytest.raises(AccessError):
        mine.browse(notes[1].id).mapped("name")


def test_create_checks_the_record_rule(aenv):
    root, ann = aenv["root"], aenv["ann"]
    root["sys.access"].search([("name", "=", "own notes")]).write(
        {"domain": "[('create_uid', '=', user.id), ('public', '=', False)]"}
    )
    ann.transaction.access_cache.clear()
    ann["test.note"].create({"name": "fine"})
    with pytest.raises(AccessError, match="not allowed to create"):
        ann["test.note"].create({"name": "public", "public": True})


def test_a_rule_reads_values_computed_just_now(aenv):
    root, ann = aenv["root"], aenv["ann"]
    root["sys.access"].create({
        "name": "remarks", "model": "test.remark", "domain": "[('public', '=', False)]",
        "can_read": True, "can_create": True, "can_write": True,
    })  # fmt: skip
    ann.transaction.access_cache.clear()
    note, public = root["test.note"].create([{"name": "a"}, {"name": "b", "public": True}])
    remark = ann["test.remark"].create({"note_id": note.id})
    with pytest.raises(AccessError, match="not allowed to create"):
        ann["test.remark"].create({"note_id": public.id})
    note.public = True  # and so is the remark, though nothing wrote it yet
    with pytest.raises(AccessError, match="not allowed to write"):
        remark.check_access("write")


def test_field_groups(aenv):
    ann, ben = aenv["ann"], aenv["ben"]
    note = ben["test.note"].create({"name": "n", "secret": "42"})
    assert note.read(["secret"])[0]["secret"] == "42"
    as_ann = note.with_env(ann)
    with pytest.raises(AccessError, match="field 'Secret'"):
        as_ann.read(["secret"])
    assert "secret" not in as_ann.read()[0]  # hidden from "all fields"
    with pytest.raises(AccessError, match="field 'Secret'"):
        ann["test.note"].create({"name": "x", "secret": "1"})


def test_rule_validation(aenv):
    root = aenv["root"]
    with pytest.raises(ValidationError, match="letters"):
        root["sys.access"].create({"name": "bad", "model": "test.note", "operations": "rx"})
    with pytest.raises(ValidationError, match="invalid domain"):
        root["sys.access"].create(
            {"name": "bad", "model": "test.note", "domain": "__import__('os')"}
        )


def test_public_methods(aenv):
    note_class = type(aenv["root"]["test.note"])
    assert api.is_public_method(note_class, "action_archive")
    assert api.is_public_method(note_class, "write")
    assert api.is_public_method(note_class, "search_read")
    assert not api.is_public_method(note_class, "action_internal")
    assert not api.is_public_method(note_class, "_helper")
    for name in (
        "sudo",
        "with_user",
        "with_context",
        "browse",
        "invalidate_model",
        "nonexistent",
        "name",
    ):
        assert not api.is_public_method(note_class, name), name
