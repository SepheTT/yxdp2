from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.document_report_service import (  # noqa: E402
    assemble_document_report,
    build_document_report,
    merge_document_results,
    validate_document_result_contract,
    validate_document_report_completeness,
    validate_single_document_result_file,
)
from app.services.document_rule_citation_service import build_rule_citation_registry_from_directory  # noqa: E402
from app.services.skill_authoring_service import load_report_template_preset  # noqa: E402


_REPO_ROOT = Path(__file__).resolve().parents[3]
_LEGACY_ASSEMBLE_PATH = _REPO_ROOT / "storage/skill-templates/bingli-zhikong-new/scripts/assemble_report.py"
_CITATION_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "chart_qc_eval"


def _load_legacy_assemble_module():
    spec = importlib.util.spec_from_file_location("legacy_assemble_report", _LEGACY_ASSEMBLE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class DocumentReportServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.legacy = _load_legacy_assemble_module()
        cls.template = load_report_template_preset("chart_qc_inpatient_v1")
        cls.citation_registry = build_rule_citation_registry_from_directory(_CITATION_FIXTURE_DIR)

    def test_report_service_matches_legacy_merge_and_warning_contract(self) -> None:
        section_files = [
            {
                "index": 0,
                "section_type": "病案首页",
                "instance_name": "病案首页",
                "checklist": {
                    "section_instance": "病案首页",
                    "items": [
                        {"id": "CF-01", "field": "患者姓名", "group": "基本信息", "rule_ref": "规则0001"},
                        {"id": "CF-02", "field": "出院时间", "group": "入出院信息", "rule_ref": "规则0038"},
                    ],
                },
            }
        ]
        batch_files = [
            {
                "checklist_category": "病案首页",
                "checklist": {
                    "items": [
                        {"id": "CF-01", "field": "患者姓名", "group": "基本信息", "rule_ref": "规则0001"},
                        {"id": "CF-02", "field": "出院时间", "group": "入出院信息", "rule_ref": "规则0038"},
                    ]
                },
            }
        ]
        result_files = [
            {
                "checklist_category": "病案首页",
                "section_results": [
                    {
                        "section_index": 0,
                        "instance_name": "病案首页",
                        "total": 2,
                        "pass_ids": ["CF-01"],
                        "na_ids": [],
                        "fails": [
                            {
                                "id": "CF-02",
                                "evidence": "出院时间：",
                                "detail": "出院时间缺失",
                            }
                        ],
                    }
                ],
            }
        ]

        merged = merge_document_results(
            section_files=section_files,
            batch_files=batch_files,
            result_files=result_files,
        )
        warnings = validate_document_report_completeness(merged, result_files=result_files)

        legacy_templates = {
            "病案首页": {
                "section_type": "病案首页",
                "instance_name": "病案首页",
                "items_map": {item["id"]: item for item in batch_files[0]["checklist"]["items"]},
                "items_order": [item["id"] for item in batch_files[0]["checklist"]["items"]],
            }
        }
        legacy_result_files = [
            {
                "section_type": "病案首页",
                "section_instance": "病案首页",
                "_batch_category": "病案首页",
                "total": 2,
                "pass_ids": ["CF-01"],
                "na_ids": [],
                "fails": [
                    {
                        "id": "CF-02",
                        "evidence": "出院时间：",
                        "detail": "出院时间缺失",
                    }
                ],
            }
        ]
        legacy_merged = self.legacy.merge_results(legacy_templates, legacy_result_files)
        legacy_warnings = self.legacy.validate_completeness(legacy_merged, legacy_templates, legacy_result_files)

        self.assertEqual(merged, legacy_merged)
        self.assertEqual(warnings, legacy_warnings)

    def test_assemble_document_report_builds_legacy_compatible_markdown(self) -> None:
        scan_bundle = {
            "scan_summary": {
                "source_file": "sample.parsed.txt",
                "sections_found": 1,
                "sections": [
                    {
                        "index": 0,
                        "file": "section_0.json",
                        "section_type": "病案首页",
                        "instance_name": "病案首页",
                        "pages": [1],
                        "char_count": 120,
                        "has_checklist": True,
                        "checklist_items": 2,
                        "evidence": "病案首页",
                    }
                ],
                "batches": [
                    {
                        "file": "batch_binganshouye.json",
                        "checklist_category": "病案首页",
                        "section_count": 1,
                        "total_chars": 120,
                        "checklist_items": 2,
                    }
                ],
                "not_identified_in_file": [{"section_type": "入院记录"}],
                "summary": {"has_checklist": 1, "no_checklist": 0, "total_checklist_items": 2},
            },
            "section_files": [
                {
                    "index": 0,
                    "section_type": "病案首页",
                    "instance_name": "病案首页",
                    "checklist": {
                        "section_instance": "病案首页",
                        "items": [
                            {"id": "CF-01", "field": "患者姓名", "group": "基本信息", "rule_ref": "规则0001"},
                            {
                                "id": "CF-02",
                                "field": "出院时间",
                                "group": "入出院信息",
                                "rule_ref": "规则0038",
                                "check": "是否填写完整（年月日时分），格式是否规范，不得为空",
                            },
                        ],
                    },
                }
            ],
            "batch_files": [
                {
                    "batch_file": "batch_binganshouye.json",
                    "checklist_category": "病案首页",
                    "sections": [{"section_index": 0, "instance_name": "病案首页"}],
                    "checklist": {
                        "items": [
                            {"id": "CF-01", "field": "患者姓名", "group": "基本信息", "rule_ref": "规则0001"},
                            {
                                "id": "CF-02",
                                "field": "出院时间",
                                "group": "入出院信息",
                                "rule_ref": "规则0038",
                                "check": "是否填写完整（年月日时分），格式是否规范，不得为空",
                            },
                        ]
                    },
                }
            ],
            "contract_summary": {
                "contract_id": "chart_qc_inpatient_v1",
                "section_result_contract": {
                    "required_keys": ["section_index", "instance_name", "total", "pass_ids", "na_ids", "fails"],
                    "fail_item_keys": ["id", "evidence", "detail"],
                    "evidence_max_chars": 120,
                    "detail_max_chars": 120,
                },
                "expected_result_files": [
                    {
                        "result_file": "result_binganshouye.json",
                        "batch_file": "batch_binganshouye.json",
                        "checklist_category": "病案首页",
                    }
                ],
            },
        }
        result_files = [
            {
                "_source_file": "/work/result_binganshouye.json",
                "checklist_category": "病案首页",
                "section_results": [
                    {
                        "section_index": 0,
                        "instance_name": "病案首页",
                        "total": 2,
                        "pass_ids": ["CF-01"],
                        "na_ids": [],
                        "fails": [
                            {
                                "id": "CF-02",
                                "evidence": "出院时间：",
                                "detail": "出院时间缺失",
                            }
                        ],
                    }
                ],
            }
        ]
        assembled = assemble_document_report(
            scan_bundle=scan_bundle,
            result_files=result_files,
            report_template=self.template,
            citation_registry=self.citation_registry,
            patient_name="张三",
        )
        report = assembled["report_markdown"]

        self.assertIn("# 住院病历质控审核报告", report)
        self.assertIn("## 一、审核概览", report)
        self.assertIn("## 二、当前文件中未识别到的必需文书", report)
        self.assertIn("## 三、质控问题明细", report)
        self.assertIn("## 五、已识别文书清单", report)
        self.assertIn("出院时间缺失", report)
        self.assertIn("当前上传文件中未识别到「入院记录」", report)
        self.assertIn("《kb_rules_excerpt.md》 规则0038", report)
        self.assertIn("出院时间不能早于入院时间", report)
        self.assertEqual(assembled["contract_validation"]["errors"], [])

    def test_result_contract_validation_surfaces_errors_in_report(self) -> None:
        scan_bundle = {
            "scan_summary": {
                "source_file": "sample.parsed.txt",
                "sections_found": 1,
                "sections": [],
                "not_identified_in_file": [],
            },
            "section_files": [
                {
                    "index": 0,
                    "section_type": "病案首页",
                    "instance_name": "病案首页",
                    "checklist": {
                        "section_instance": "病案首页",
                        "items": [
                            {"id": "CF-01", "field": "患者姓名", "group": "基本信息", "rule_ref": "规则0001"},
                            {
                                "id": "CF-02",
                                "field": "出院时间",
                                "group": "入出院信息",
                                "rule_ref": "规则0038",
                                "check": "是否填写完整（年月日时分），格式是否规范，不得为空",
                            },
                        ],
                    },
                }
            ],
            "batch_files": [
                {
                    "batch_file": "batch_binganshouye.json",
                    "checklist_category": "病案首页",
                    "sections": [{"section_index": 0, "instance_name": "病案首页"}],
                    "checklist": {
                        "items": [
                            {"id": "CF-01", "field": "患者姓名", "group": "基本信息", "rule_ref": "规则0001"},
                            {
                                "id": "CF-02",
                                "field": "出院时间",
                                "group": "入出院信息",
                                "rule_ref": "规则0038",
                                "check": "是否填写完整（年月日时分），格式是否规范，不得为空",
                            },
                        ]
                    },
                }
            ],
            "contract_summary": {
                "contract_id": "chart_qc_inpatient_v1",
                "section_result_contract": {
                    "required_keys": ["section_index", "instance_name", "total", "pass_ids", "na_ids", "fails"],
                    "fail_item_keys": ["id", "evidence", "detail"],
                    "evidence_max_chars": 120,
                    "detail_max_chars": 120,
                },
                "expected_result_files": [
                    {
                        "result_file": "result_binganshouye.json",
                        "batch_file": "batch_binganshouye.json",
                        "checklist_category": "病案首页",
                    }
                ],
            },
        }
        result_files = [
            {
                "_source_file": "/work/result_binganshouye.json",
                "checklist_category": "病案首页",
                "section_results": [
                    {
                        "section_index": 0,
                        "instance_name": "病案首页",
                        "total": 1,
                        "pass_ids": ["CF-01"],
                        "na_ids": [],
                        "fails": [
                            {
                                "id": "CF-02",
                                "evidence": "出院时间：",
                                "detail": "出院时间缺失",
                            }
                        ],
                    }
                ],
            }
        ]

        validation = validate_document_result_contract(scan_bundle=scan_bundle, result_files=result_files)
        self.assertIn("total_declared_mismatch", {item["code"] for item in validation["errors"]})

        assembled = assemble_document_report(
            scan_bundle=scan_bundle,
            result_files=result_files,
            report_template=self.template,
            citation_registry=self.citation_registry,
            patient_name="张三",
        )
        report = assembled["report_markdown"]

        # Service still renders report_markdown (so downstream adapters keep a
        # stable contract), BUT publishable=False + fatal_errors populated so
        # runtime callers know NOT to ship the Markdown to /output/report.md.
        self.assertGreater(len(assembled["contract_validation"]["errors"]), 0)
        self.assertFalse(assembled["publishable"])
        self.assertGreater(len(assembled["fatal_errors"]), 0)
        self.assertIn("以下结果契约校验失败", report)
        self.assertIn("total=1，期望 2", report)

    def test_assemble_report_is_publishable_when_contract_passes(self) -> None:
        """publishable=True when validate_document_result_contract returns no errors."""
        scan_bundle = {
            "scan_summary": {
                "source_file": "ok.parsed.txt",
                "sections_found": 1,
                "sections": [
                    {
                        "index": 0,
                        "section_type": "病案首页",
                        "instance_name": "病案首页",
                        "pages": [1],
                        "evidence": "",
                    }
                ],
                "not_identified_in_file": [],
            },
            "section_files": [
                {
                    "index": 0,
                    "section_type": "病案首页",
                    "instance_name": "病案首页",
                    "pages": [1],
                    "char_count": 20,
                    "text": "病案首页……",
                    "checklist": {
                        "items": [
                            {"id": "CF-01", "field": "姓名", "severity": "严重缺陷"},
                        ],
                    },
                }
            ],
            "batch_files": [
                {
                    "batch_file": "batch_binganshouye.json",
                    "checklist_category": "病案首页",
                    "sections": [
                        {
                            "section_index": 0,
                            "instance_name": "病案首页",
                            "pages": [1],
                            "char_count": 20,
                            "text": "病案首页……",
                        }
                    ],
                    "checklist": {
                        "items": [
                            {"id": "CF-01", "field": "姓名", "severity": "严重缺陷"},
                        ],
                    },
                }
            ],
            "contract_summary": {
                "contract_id": "chart_qc_inpatient_v1",
                "section_result_contract": {
                    "required_keys": ["section_index", "instance_name", "total", "pass_ids", "na_ids", "fails"],
                    "fail_item_keys": ["id", "evidence", "detail"],
                    "evidence_max_chars": 120,
                    "detail_max_chars": 120,
                },
                "expected_result_files": [
                    {
                        "result_file": "result_binganshouye.json",
                        "batch_file": "batch_binganshouye.json",
                        "checklist_category": "病案首页",
                    }
                ],
            },
        }
        result_files = [
            {
                "_source_file": "result_binganshouye.json",
                "checklist_category": "病案首页",
                "section_results": [
                    {
                        "section_index": 0,
                        "instance_name": "病案首页",
                        "total": 1,
                        "pass_ids": ["CF-01"],
                        "na_ids": [],
                        "fails": [],
                    }
                ],
            }
        ]
        assembled = assemble_document_report(
            scan_bundle=scan_bundle,
            result_files=result_files,
            report_template=self.template,
            citation_registry=self.citation_registry,
        )
        self.assertEqual(assembled["contract_validation"]["errors"], [])
        self.assertTrue(assembled["publishable"])
        self.assertEqual(assembled["fatal_errors"], [])

    def test_contract_validation_uses_source_file_for_multi_batch_attribution(self) -> None:
        """Same checklist_category split across multiple batches must be routed by _source_file.

        Regression guard: before _source_file injection, both result files in a
        multi-batch category mapped to the first expected_result_file, which
        produced false ``duplicate_result_file`` on batch 1 and
        ``missing_result_file`` on batch 2.
        """
        scan_bundle = {
            "scan_summary": {
                "source_file": "multi.parsed.txt",
                "sections_found": 2,
                "sections": [],
                "not_identified_in_file": [],
            },
            "section_files": [],
            "batch_files": [
                {
                    "batch_file": "batch_jianchabaogao_1.json",
                    "checklist_category": "检查检验报告",
                    "sections": [{"section_index": 0, "instance_name": "检验 A"}],
                    "checklist": {"items": [{"id": "ER-01"}]},
                },
                {
                    "batch_file": "batch_jianchabaogao_2.json",
                    "checklist_category": "检查检验报告",
                    "sections": [{"section_index": 1, "instance_name": "检验 B"}],
                    "checklist": {"items": [{"id": "ER-01"}]},
                },
            ],
            "contract_summary": {
                "contract_id": "chart_qc_inpatient_v1",
                "section_result_contract": {
                    "required_keys": ["section_index", "instance_name", "total", "pass_ids", "na_ids", "fails"],
                    "fail_item_keys": ["id", "evidence", "detail"],
                    "evidence_max_chars": 120,
                    "detail_max_chars": 120,
                },
                "expected_result_files": [
                    {
                        "result_file": "result_jianchabaogao_1.json",
                        "batch_file": "batch_jianchabaogao_1.json",
                        "checklist_category": "检查检验报告",
                    },
                    {
                        "result_file": "result_jianchabaogao_2.json",
                        "batch_file": "batch_jianchabaogao_2.json",
                        "checklist_category": "检查检验报告",
                    },
                ],
            },
        }
        result_files = [
            {
                "_source_file": "result_jianchabaogao_1.json",
                "checklist_category": "检查检验报告",
                "section_results": [
                    {
                        "section_index": 0,
                        "instance_name": "检验 A",
                        "total": 1,
                        "pass_ids": ["ER-01"],
                        "na_ids": [],
                        "fails": [],
                    }
                ],
            },
            {
                "_source_file": "result_jianchabaogao_2.json",
                "checklist_category": "检查检验报告",
                "section_results": [
                    {
                        "section_index": 1,
                        "instance_name": "检验 B",
                        "total": 1,
                        "pass_ids": ["ER-01"],
                        "na_ids": [],
                        "fails": [],
                    }
                ],
            },
        ]
        validation = validate_document_result_contract(
            scan_bundle=scan_bundle, result_files=result_files
        )
        codes = {item["code"] for item in validation["errors"]}
        self.assertNotIn("duplicate_result_file", codes)
        self.assertNotIn("missing_result_file", codes)
        # Each expected_result_file must have been resolved to a distinct result.
        self.assertEqual(len(validation["errors"]), 0)

    def test_high_confidence_field_hint_mismatch_surfaces_warning(self) -> None:
        scan_bundle = {
            "scan_summary": {
                "source_file": "field_homepage_a.txt",
                "sections_found": 1,
                "sections": [],
                "not_identified_in_file": [],
            },
            "section_files": [
                {
                    "index": 0,
                    "section_type": "病案首页",
                    "instance_name": "病案首页",
                    "field_hints": [
                        {
                            "item_id": "CF-11",
                            "field": "出院时间",
                            "suggested_result": "fail",
                            "confidence": "high",
                            "reason": "empty_value",
                            "evidence": "出院时间：",
                        }
                    ],
                    "checklist": {
                        "section_instance": "病案首页",
                        "items": [
                            {"id": "CF-11", "field": "出院时间", "group": "入出院信息", "rule_ref": "规则0038"},
                        ],
                    },
                }
            ],
            "batch_files": [
                {
                    "checklist_category": "病案首页",
                    "sections": [{"section_index": 0, "instance_name": "病案首页"}],
                    "checklist": {
                        "items": [
                            {"id": "CF-11", "field": "出院时间", "group": "入出院信息", "rule_ref": "规则0038"},
                        ]
                    },
                }
            ],
            "contract_summary": {"expected_result_files": [], "section_result_contract": {}},
        }
        result_files = [
            {
                "checklist_category": "病案首页",
                "section_results": [
                    {
                        "section_index": 0,
                        "instance_name": "病案首页",
                        "total": 1,
                        "pass_ids": ["CF-11"],
                        "na_ids": [],
                        "fails": [],
                    }
                ],
            }
        ]

        assembled = assemble_document_report(
            scan_bundle=scan_bundle,
            result_files=result_files,
            report_template=self.template,
            citation_registry=self.citation_registry,
        )

        self.assertTrue(
            any(
                warning.get("item_id") == "CF-11"
                and "字段级确定性提示建议 fail" in str(warning.get("warning") or "")
                for warning in assembled["warnings"]
            )
        )


class ValidateSingleDocumentResultFileTests(unittest.TestCase):
    """Single-file validator is shared by run-end contract and write-time prevalidation."""

    def _scan_bundle(self) -> dict:
        return {
            "batch_files": [
                {
                    "batch_file": "batch_binganshouye.json",
                    "checklist_category": "病案首页",
                    "sections": [{"section_index": 0, "instance_name": "病案首页"}],
                    "checklist": {
                        "items": [
                            {"id": "CF-01", "field": "患者姓名"},
                            {"id": "CF-02", "field": "出院时间"},
                        ]
                    },
                }
            ],
            "contract_summary": {
                "section_result_contract": {
                    "required_keys": ["section_index", "instance_name", "total", "pass_ids", "na_ids", "fails"],
                    "fail_item_keys": ["id", "evidence", "detail"],
                    "evidence_max_chars": 80,
                    "detail_max_chars": 80,
                },
                "expected_result_files": [
                    {
                        "result_file": "result_binganshouye.json",
                        "batch_file": "batch_binganshouye.json",
                        "checklist_category": "病案首页",
                    }
                ],
            },
        }

    def test_clean_payload_returns_no_errors(self) -> None:
        payload = {
            "checklist_category": "病案首页",
            "section_results": [
                {
                    "section_index": 0,
                    "instance_name": "病案首页",
                    "total": 2,
                    "pass_ids": ["CF-01", "CF-02"],
                    "na_ids": [],
                    "fails": [],
                }
            ],
        }
        result = validate_single_document_result_file(
            scan_bundle=self._scan_bundle(),
            result_file_name="result_binganshouye.json",
            result_payload=payload,
        )
        self.assertEqual(result["errors"], [])

    def test_instance_name_mismatch_surfaces_verbatim_copy_message(self) -> None:
        """F: error message must teach LLM to copy batch instance_name verbatim."""
        payload = {
            "checklist_category": "病案首页",
            "section_results": [
                {
                    "section_index": 0,
                    "instance_name": "住院病历首页",  # wrong, LLM renamed
                    "total": 2,
                    "pass_ids": ["CF-01", "CF-02"],
                    "na_ids": [],
                    "fails": [],
                }
            ],
        }
        result = validate_single_document_result_file(
            scan_bundle=self._scan_bundle(),
            result_file_name="result_binganshouye.json",
            result_payload=payload,
        )
        codes = {e["code"] for e in result["errors"]}
        self.assertIn("section_instance_mismatch", codes)
        mismatch = next(e for e in result["errors"] if e["code"] == "section_instance_mismatch")
        self.assertIn("逐字复制", mismatch["message"])
        self.assertIn("病案首页", mismatch["message"])

    def test_section_count_mismatch_is_error(self) -> None:
        """A+: writing fewer section_results than batch.sections must fail validation."""
        payload = {
            "checklist_category": "病案首页",
            "section_results": [],  # empty — mismatch with 1 expected section
        }
        result = validate_single_document_result_file(
            scan_bundle=self._scan_bundle(),
            result_file_name="result_binganshouye.json",
            result_payload=payload,
        )
        codes = {e["code"] for e in result["errors"]}
        self.assertIn("section_count_mismatch", codes)

    def test_unexpected_result_file_returns_dedicated_error(self) -> None:
        payload = {
            "checklist_category": "病案首页",
            "section_results": [],
        }
        result = validate_single_document_result_file(
            scan_bundle=self._scan_bundle(),
            result_file_name="result_notinexpected.json",
            result_payload=payload,
        )
        codes = {e["code"] for e in result["errors"]}
        self.assertEqual(codes, {"unexpected_result_file"})

    def test_empty_expected_list_returns_no_errors(self) -> None:
        """When no expected_result_files configured, skip single-file validation."""
        bundle = self._scan_bundle()
        bundle["contract_summary"]["expected_result_files"] = []
        result = validate_single_document_result_file(
            scan_bundle=bundle,
            result_file_name="result_anything.json",
            result_payload={"checklist_category": "x", "section_results": []},
        )
        self.assertEqual(result["errors"], [])

    def test_instance_name_exact_match_passes_without_warning(self) -> None:
        """P2-a baseline: byte-exact match should not generate any warning."""
        payload = {
            "checklist_category": "病案首页",
            "section_results": [
                {
                    "section_index": 0,
                    "instance_name": "病案首页",
                    "total": 2,
                    "pass_ids": ["CF-01", "CF-02"],
                    "na_ids": [],
                    "fails": [],
                }
            ],
        }
        result = validate_single_document_result_file(
            scan_bundle=self._scan_bundle(),
            result_file_name="result_binganshouye.json",
            result_payload=payload,
        )
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["warnings"], [])

    def test_instance_name_smart_quote_vs_straight_passes_with_warning(self) -> None:
        """P2-a core: smart quotes vs straight quotes should pass under narrow
        normalization, but record a warning so ops can see the match was relaxed."""
        bundle = self._scan_bundle()
        bundle["batch_files"][0]["sections"][0]["instance_name"] = "首次病程记录“确诊”过敏性紫癜"
        bundle["contract_summary"]["expected_result_files"][0] = {
            "result_file": "result_shoucibingcheng.json",
            "batch_file": "batch_binganshouye.json",
            "checklist_category": "病案首页",
        }
        payload = {
            "checklist_category": "病案首页",
            "section_results": [
                {
                    "section_index": 0,
                    "instance_name": '首次病程记录"确诊"过敏性紫癜',  # straight quotes
                    "total": 2,
                    "pass_ids": ["CF-01", "CF-02"],
                    "na_ids": [],
                    "fails": [],
                }
            ],
        }
        result = validate_single_document_result_file(
            scan_bundle=bundle,
            result_file_name="result_shoucibingcheng.json",
            result_payload=payload,
        )
        error_codes = {e["code"] for e in result["errors"]}
        warn_codes = {w["code"] for w in result["warnings"]}
        self.assertNotIn("section_instance_mismatch", error_codes)
        self.assertIn("section_instance_name_normalized", warn_codes)

    def test_instance_name_genuinely_different_still_fails(self) -> None:
        """P2-a guardrail: normalization must not let truly different names through."""
        payload = {
            "checklist_category": "病案首页",
            "section_results": [
                {
                    "section_index": 0,
                    "instance_name": "完全不同的标题 OCR 碎片 xyz 123",
                    "total": 2,
                    "pass_ids": ["CF-01", "CF-02"],
                    "na_ids": [],
                    "fails": [],
                }
            ],
        }
        result = validate_single_document_result_file(
            scan_bundle=self._scan_bundle(),
            result_file_name="result_binganshouye.json",
            result_payload=payload,
        )
        codes = {e["code"] for e in result["errors"]}
        self.assertIn("section_instance_mismatch", codes)
        self.assertEqual(result["warnings"], [])


class NormalizeInstanceNameForCompareTests(unittest.TestCase):
    """Unit coverage for the narrow normalizer — keep the behavior locked down
    so future tweaks don't silently widen what passes as 'equivalent'."""

    def test_identity_on_plain_string(self) -> None:
        from app.services.document_report_service import _normalize_instance_name_for_compare

        self.assertEqual(
            _normalize_instance_name_for_compare("病案首页"),
            "病案首页",
        )

    def test_smart_quotes_mapped_to_straight(self) -> None:
        from app.services.document_report_service import _normalize_instance_name_for_compare

        self.assertEqual(
            _normalize_instance_name_for_compare("“确诊”"),
            '"确诊"',
        )
        self.assertEqual(
            _normalize_instance_name_for_compare("‘a’"),
            "'a'",
        )

    def test_zero_width_chars_stripped(self) -> None:
        from app.services.document_report_service import _normalize_instance_name_for_compare

        self.assertEqual(
            _normalize_instance_name_for_compare("病案\u200b首\ufeff页"),
            "病案首页",
        )

    def test_whitespace_folded_to_single_space_and_trimmed(self) -> None:
        from app.services.document_report_service import _normalize_instance_name_for_compare

        self.assertEqual(
            _normalize_instance_name_for_compare("  a\t\tb\n  c  "),
            "a b c",
        )

    def test_nfkc_fullwidth_to_halfwidth(self) -> None:
        from app.services.document_report_service import _normalize_instance_name_for_compare

        self.assertEqual(
            _normalize_instance_name_for_compare("ＡＢＣ１２３"),
            "ABC123",
        )
