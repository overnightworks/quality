import pytest

from quality import layout

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (
            ["pyproject.toml", "src/shop/__init__.py", "src/shop/clients.py", "src/shop/pay/gateway.py"],
            {"src/shop/__init__.py": "shop", "src/shop/clients.py": "shop.clients", "src/shop/pay/gateway.py": "shop.pay.gateway"},
        ),
        (
            ["services/api/pyproject.toml", "services/api/src/api/routes.py", "src/other/x.py"],
            {"services/api/src/api/routes.py": "api.routes"},
        ),
        (["pyproject.toml", "src/single.py", "scripts/tool.py", "tests/test_a.py"], {}),
        (["src/shop/clients.py"], {}),
    ],
    ids=["a package, its init and a subpackage", "a member project", "no module outside a package", "no project"],
)
def test_a_module_is_named_by_its_path_inside_a_package_of_a_project(paths, expected):
    assert layout.module_names(paths) == expected
