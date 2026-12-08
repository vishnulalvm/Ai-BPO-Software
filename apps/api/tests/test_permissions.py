import itertools

import pytest

from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.identity.permissions import ROLE_PERMISSIONS, ROLE_RANK, Permission, can, outranks

P = Permission


@pytest.mark.parametrize(
    ("permission", "allowed"),
    [
        (P.TASKS_CREATE, {Role.OWNER, Role.ADMIN, Role.MANAGER, Role.OPERATOR}),
        (P.TASKS_MANAGE, {Role.OWNER, Role.ADMIN, Role.MANAGER, Role.OPERATOR}),
        (P.CHAT_USE, {Role.OWNER, Role.ADMIN, Role.MANAGER, Role.OPERATOR}),
        (P.SCHEDULES_MANAGE, {Role.OWNER, Role.ADMIN, Role.MANAGER, Role.OPERATOR}),
        (P.APPROVALS_DECIDE, {Role.OWNER, Role.ADMIN, Role.MANAGER}),
        (P.AGENTS_EDIT, {Role.OWNER, Role.ADMIN}),
        (P.INTEGRATIONS_MANAGE, {Role.OWNER, Role.ADMIN}),
        (P.SETTINGS_EDIT, {Role.OWNER, Role.ADMIN}),
        (P.MEMBERS_MANAGE, {Role.OWNER, Role.ADMIN}),
        (P.BILLING_MANAGE, {Role.OWNER}),
        (P.COMPANY_DELETE, {Role.OWNER}),
    ],
)
def test_who_may_do_what(permission: Permission, allowed: set[Role]) -> None:
    assert {role for role in Role if can(role, permission)} == allowed


def test_the_table_above_covers_every_permission_and_role() -> None:
    assert set(ROLE_PERMISSIONS) == set(Role) == set(ROLE_RANK)
    assert ROLE_PERMISSIONS[Role.OWNER] == frozenset(Permission)
    assert ROLE_PERMISSIONS[Role.VIEWER] == frozenset()


def test_each_role_can_do_everything_the_role_below_can() -> None:
    ordered = sorted(Role, key=ROLE_RANK.__getitem__)
    for lower, higher in itertools.pairwise(ordered):
        assert ROLE_PERMISSIONS[lower] < ROLE_PERMISSIONS[higher] or lower is Role.VIEWER
        assert outranks(higher, lower)
        assert not outranks(lower, higher)
    assert not outranks(Role.ADMIN, Role.ADMIN)
