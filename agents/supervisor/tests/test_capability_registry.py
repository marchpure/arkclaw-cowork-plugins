import unittest

from test_support import install_test_stubs

install_test_stubs()

from capability_registry import (  # noqa: E402
    CapabilityDescriptor,
    CapabilityRegistry,
    CapabilityType,
    build_default_capability_registry,
)

from planner.planner import SubAgentEndpoint  # noqa: E402


class CapabilityRegistryTest(unittest.TestCase):
    def test_registry_registers_and_groups_capabilities(self):
        registry = CapabilityRegistry()
        registry.register(
            CapabilityDescriptor(
                name="demo_search",
                type=CapabilityType.AI_SEARCH,
                description="demo",
            )
        )

        self.assertEqual("demo_search", registry.get("demo_search").name)
        self.assertEqual(
            ["demo_search"],
            [item.name for item in registry.list_by_type(CapabilityType.AI_SEARCH)],
        )
        self.assertIn("demo_search [ai_search]", registry.describe_for_planner())

    def test_default_registry_contains_builtin_and_a2a_capabilities(self):
        registry = build_default_capability_registry(
            [
                SubAgentEndpoint(
                    agent_name="demo_agent",
                    base_url="http://example.test/a2a/jsonrpc",
                    description="demo A2A agent",
                    agent_card_id="agent-card-1",
                )
            ]
        )

        self.assertEqual(CapabilityType.A2A.value, registry.get("demo_agent").type_value)
        self.assertEqual(CapabilityType.AI_SEARCH.value, registry.get("ai_search").type_value)
        self.assertEqual(
            "demo A2A agent",
            registry.get("demo_agent").description,
        )


if __name__ == "__main__":
    unittest.main()
