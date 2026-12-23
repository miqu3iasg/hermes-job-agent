import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from job_agent.companies import add_company, enabled_by_ats, new_company, remove_company, set_enabled


class CompaniesTest(unittest.TestCase):
    def test_dynamic_registry_add_disable_remove(self):
        registry = {"version": 2, "companies": []}
        company = new_company("Empresa X", "greenhouse", "https://boards.greenhouse.io/empresa-x",
                              tags=["Brasil", "fintech"], priority=1)
        self.assertTrue(add_company(registry, company))
        self.assertEqual(enabled_by_ats(registry)["greenhouse"], ["empresa-x"])
        self.assertFalse(add_company(registry, company))  # atualiza, não duplica
        self.assertEqual(len(registry["companies"]), 1)
        self.assertTrue(set_enabled(registry, "greenhouse", "empresa-x", False))
        self.assertEqual(enabled_by_ats(registry)["greenhouse"], [])
        self.assertTrue(remove_company(registry, "greenhouse", "empresa-x"))
        self.assertEqual(registry["companies"], [])


if __name__ == "__main__":
    unittest.main()
