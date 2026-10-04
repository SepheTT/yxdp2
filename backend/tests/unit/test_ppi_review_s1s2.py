"""S1/S2 fixtures are synthetic and never read the user workbook."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import csv
import json
import tempfile
import unittest

from openpyxl import Workbook
from app.services.ppi_review_content import identify_drug, load_content
from app.services.table_supply_days import compute_supply_days
from app.services.table_prescription_material import prepare_table_prescriptions, TableMaterialError
from app.services.table_review_result_contract import (
    bind_guideline_delivery, build_judgement_material, validate_table_review_result,
    GuidelineDelivery, TableReviewProtocolError,
)
from app.services.knowledge_source_projection_service import HostReceiptRegistry

MAPPING = dict(prescription_id="A", patient_id="B", diagnoses="C", age="D",
               **{"medications.raw_name":"E", "medications.specification":"F",
                  "medications.quantity":"G", "medications.dose":"H",
                  "medications.frequency":"I", "medications.route":"J"})


def workbook(path, sizes=(2,), two_headers=False, same_patient=True):
    wb=Workbook()
    ws=wb.active
    ws.title="synthetic"
    if two_headers:
        ws.append(["table title"])
        ws.append(["处方号","患者ID","诊断","年龄","药品","","","","",""])
        ws.append(["","","","","药名","规格","数量","剂量","频次","途径"])
        ws.merge_cells("E2:J2")
        for col in "ABCD":
            ws.merge_cells(f"{col}2:{col}3")
        start=4
    else:
        ws.append(["处方号","患者ID","诊断","年龄","药名","规格","数量","剂量","频次","途径"])
        start=2
    row=start
    for index,size in enumerate(sizes):
        for offset in range(size):
            ws.append([f"rx-{index}" if offset==0 else "",
                       "synthetic-person" if same_patient and offset==0 else "",
                       "合成明确诊断" if offset==0 else "", "40" if offset==0 else "",
                       "艾司奥美拉唑镁肠溶片" if offset==0 else "合成其他药",
                       "20mg", 14, "20mg", "bid", "口服"])
        if size>1:
            for col in "ABCD":
                ws.merge_cells(f"{col}{row}:{col}{row+size-1}")
        row+=size
    wb.save(path)
    wb.close()


class TableMaterialTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"synthetic.xlsx"

    def parse(self, **kwargs):
        options=dict(file_id="synthetic-file",sheet="synthetic",header_rows=[1],
                     data_start_row=2,column_mapping=MAPPING)
        options.update(kwargs)
        return prepare_table_prescriptions(self.path,**options)

    def edit(self, action):
        from openpyxl import load_workbook
        wb=load_workbook(self.path)
        action(wb.active)
        wb.save(self.path)
        wb.close()

    def test_one_to_five_rows_and_same_patient_keeps_prescriptions_separate(self):
        workbook(self.path,(1,2,3,4,5))
        result=self.parse()
        self.assertEqual([len(p["medications"]) for p in result["prescriptions"]],[1,2,3,4,5])
        self.assertEqual(result["structure_preview"]["prescriptions"],5)
        self.assertEqual(result["structure_preview"]["ppi_lines"],5)
        self.assertTrue(all(p["status"]=="ready" for p in result["prescriptions"]))

    def test_sixty_122_two_headers_and_merged_provenance(self):
        workbook(self.path, (1,)*26+(2,)*14+(3,)*15+(4,)*2+(5,)*3, True)
        result=self.parse(header_rows=[2,3],data_start_row=4)
        preview=result["structure_preview"]
        self.assertEqual((preview["prescriptions"],preview["drug_lines"]),(60,122))
        self.assertEqual(preview["supply_days_computed"],122)
        self.assertEqual(preview["ppi_lines"],60)
        self.assertEqual(result["headers"][4]["levels"],["药品","药名"])
        merged=result["prescriptions"][26]
        ref=next(r for r in merged["cell_refs"].values() if r["field"]=="diagnoses"
                 and r["coordinate"]!=r["anchor"])
        self.assertTrue(ref["anchor"].startswith("C"))
        self.assertEqual(len(merged["medications"]),2)

    def test_repeat_key_does_not_silently_join(self):
        workbook(self.path,(1,1,1))
        self.edit(lambda ws: setattr(ws["A4"],"value","rx-0"))
        result=self.parse()
        self.assertEqual(len(result["prescriptions"]),3)
        self.assertEqual([p["status"] for p in result["prescriptions"]],["blocked","ready","blocked"])

    def test_conflicting_date_or_department_blocks_contiguous_key(self):
        workbook(self.path,(1,1))
        self.edit(lambda ws: setattr(ws["A3"],"value","rx-0"))
        self.edit(lambda ws: setattr(ws["C3"],"value","合成矛盾诊断"))
        p=self.parse()["prescriptions"][0]
        self.assertEqual(len(p["medications"]),2)
        self.assertIn("prescription_field_conflict",[g["reason"] for g in p["gaps"]])

    def test_orphan_empty_key_is_never_filled_from_previous(self):
        workbook(self.path,(1,1))
        self.edit(lambda ws: setattr(ws["A3"],"value",None))
        result=self.parse()
        self.assertEqual(len(result["prescriptions"]),2)
        self.assertEqual(result["prescriptions"][1]["status"],"blocked")

    def test_explicit_sheet_isolated_from_same_key_on_other_sheet(self):
        workbook(self.path,(1,))
        from openpyxl import load_workbook
        wb=load_workbook(self.path)
        wb.copy_worksheet(wb.active).title="other"
        wb.save(self.path); wb.close()
        a=self.parse()
        b=self.parse(sheet="other")
        self.assertEqual(len(a["prescriptions"]),1)
        self.assertNotEqual(a["prescriptions"][0]["item_key"],b["prescriptions"][0]["item_key"])

    def test_invalid_mapping_headers_sheet_and_out_of_bounds(self):
        workbook(self.path,(1,))
        for changes in ({"sheet":"absent"},{"header_rows":[1,1]}, {"data_start_row":1},
                        {"column_mapping":dict(MAPPING,age="A")},
                        {"column_mapping":dict(MAPPING,age="Z")},
                        {"column_mapping":{"medications.raw_name":"E"}}):
            with self.subTest(changes=changes), self.assertRaises(TableMaterialError):
                self.parse(**changes)

    def test_merge_crosses_data_boundary_or_drug_rows(self):
        workbook(self.path,(2,))
        self.edit(lambda ws: ws.merge_cells("E2:E3"))
        self.assertEqual(self.parse()["prescriptions"][0]["status"],"blocked")
        with self.assertRaisesRegex(TableMaterialError,"merge_crosses_data_boundary"):
            self.parse(data_start_row=3)

    def test_horizontal_data_merge_cannot_fake_two_fields(self):
        workbook(self.path,(1,))
        self.edit(lambda ws: ws.merge_cells("A2:B2"))
        with self.assertRaisesRegex(TableMaterialError,"data_merge_mapping_conflict"):
            self.parse()

    def test_bare_class_label_is_not_silently_skipped(self):
        workbook(self.path,(1,))
        self.edit(lambda ws: setattr(ws["E2"],"value","PPI"))
        self.assertEqual(self.parse()["prescriptions"][0]["status"],"blocked")

    def test_formula_values_rejected_without_using_cached_guess(self):
        workbook(self.path,(1,))
        self.edit(lambda ws: setattr(ws["G2"],"value","=7*2"))
        with self.assertRaisesRegex(TableMaterialError,"formula"):
            self.parse()

    def test_csv_requires_explicit_keys_and_retains_unknown_drugs(self):
        self.path=self.path.with_suffix(".csv")
        with self.path.open("w",newline="") as f:
            writer=csv.writer(f)
            writer.writerows([["id","drug"],["rx-1","奥美拉唑"],["rx-1","未知合成药"],["","未知合成药"]])
        result=self.parse(column_mapping={"prescription_id":"A","medications.raw_name":"B"})
        self.assertEqual(len(result["prescriptions"][0]["medications"]),2)
        self.assertEqual(result["prescriptions"][1]["status"],"blocked")

    def test_structure_preview_excludes_patient_values(self):
        workbook(self.path,(2,))
        preview=json.dumps(self.parse()["structure_preview"],ensure_ascii=False)
        self.assertNotIn("synthetic-person",preview)
        self.assertNotIn("合成明确诊断",preview)
        self.assertNotIn("rx-0",preview)

    def test_legacy_parser_results_unchanged_after_new_owner(self):
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file
        workbook(self.path,(2,))
        before=parse_table_file(self.path,file_id="synthetic-file",file_name="synthetic.xlsx",parser_preset={})
        self.parse()
        after=parse_table_file(self.path,file_id="synthetic-file",file_name="synthetic.xlsx",parser_preset={})
        self.assertEqual(before,after)


class SupplyDaysTests(unittest.TestCase):
    def compute(self, **kwargs):
        fields=dict(specification="20mg",quantity=14,dose="20mg",frequency="bid")
        fields.update(kwargs)
        return compute_supply_days(fields)

    def test_formula_decimal_mass_conversion_and_partial_days(self):
        self.assertEqual(self.compute()["days"],"7")
        self.assertEqual(self.compute(specification="0.02g")["days"],"7")
        self.assertEqual(self.compute(quantity=1,frequency="tid")["days"],"0.3333333333333333333333333333")
        self.assertEqual(self.compute(frequency="q8h",quantity=3)["days"],"1")

    def test_pack_and_count_units_only_when_explicit(self):
        self.assertEqual(self.compute(specification="20mg×14片/盒",quantity="2盒",dose="1片",frequency="qd")["days"],"28")
        self.assertEqual(self.compute(specification="20mg×14片/盒",quantity="14片",dose="20mg",frequency="qd")["days"],"14")
        self.assertEqual(self.compute(specification="20mg×14片/盒",quantity=2)["reason"],"quantity_pack_unit_ambiguous")
        self.assertEqual(self.compute(dose="1片")["reason"],"dose_count_unit_unverified")

    def test_gaps_never_guessed(self):
        for changes in (dict(dose="20ml"),dict(frequency="prn"),dict(frequency="st"),
                        dict(quantity=0),dict(quantity=-1),dict(dose="20"),
                        dict(specification="100ml:0.9g:2g"),dict(specification="20mg",quantity="1盒"),
                        dict(dose=""),dict(specification="20mg",dose="2-4mg")):
            with self.subTest(changes=changes):
                result=self.compute(**changes)
                self.assertEqual(result["status"],"gap")
                self.assertIsNone(result["days"])
                self.assertTrue(result["reason"])

    def test_volume_does_not_need_unproven_mass_concentration(self):
        self.assertEqual(self.compute(specification="100ml",quantity=2,dose="200ml",frequency="qd")["days"],"1")

    def test_export_packaging_column_is_explicit_quantity_unit(self):
        self.assertEqual(self.compute(specification="20mg*14",quantity=2,packaging="盒",frequency="qd")["days"],"28")
        self.assertEqual(self.compute(specification="20mg*14",quantity=14,packaging="片",frequency="qd")["days"],"14")
        self.assertEqual(self.compute(specification="20mg*14",quantity=2)["reason"],"quantity_pack_unit_ambiguous")
        self.assertEqual(self.compute(specification="20mg*0",packaging="盒")["reason"],"nonpositive_input")
        self.assertEqual(self.compute(quantity="1片",packaging="盒")["reason"],"quantity_packaging_unit_conflict")

    def test_total_volume_and_mass_specification_choose_dose_dimension(self):
        self.assertEqual(self.compute(specification="100ml:0.9g",quantity=2,dose="100ml",frequency="qd")["days"],"2")
        self.assertEqual(self.compute(specification="100ml:0.9g",quantity=2,dose="900mg",frequency="qd")["days"],"2")

    def test_input_cell_refs_are_preserved(self):
        refs={k:{"ref_id":k} for k in ("specification","quantity","dose","frequency")}
        self.assertEqual(compute_supply_days(dict(specification="20mg",quantity=7,dose="20mg",frequency="qd"),refs)["input_refs"],list(refs))


class ReviewContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path=Path(self.tmp.name)/"synthetic.xlsx"
        workbook(path,(2,1))
        self.prescription=prepare_table_prescriptions(path,file_id="synthetic-file",sheet="synthetic",
            header_rows=[1],data_start_row=2,column_mapping=MAPPING)["prescriptions"][0]
        self.registry=HostReceiptRegistry(request_id="synthetic-turn",run_id="synthetic-run")
        self.receipt=self.registry.mint(document_id="synthetic-guideline",document_name="合成指南",
            usage="formal_evidence",runtime_owner="workflow",chunk_id="synthetic-chunk",page_no=7,
            parse_run_id="synthetic-parse",projection_id="synthetic-projection",
            excerpt="合成指南已交付依据。未交付尾段。",origin_run_id="synthetic-run")
        self.allowed=frozenset({"synthetic-guideline"})
        self.delivery=bind_guideline_delivery(registry=self.registry,run_id="synthetic-run",
            item_key=self.prescription["item_key"],source_ref=self.receipt.source_ref,
            delivered_text="合成指南已交付依据。",allowed_document_ids=self.allowed)
        material=build_judgement_material(self.prescription)
        self.fact_claims=[dict(ref_id=ref["ref_id"],quote=ref["value"])
                          for ref in material["cell_refs"].values() if ref["value"]]
        self.model={"item_key":self.prescription["item_key"],"checks":[
            dict(check_key=c["check_key"],issue_type=c["issue_type"],assessability="checked",
                 verdict="合理",reason="合成理由",recommendation="合成建议",
                 medication_ids=[d["medication_id"] for d in self.prescription["medications"]],
                 fact_refs=deepcopy(self.fact_claims),
                 basis=[dict(source_ref=self.receipt.source_ref,quote="合成指南已交付依据。")])
            for c in load_content()["checks"]]}

    def run_contract(self, **kwargs):
        options=dict(run_id="synthetic-run",registry=self.registry,
                     deliveries=(self.delivery,),allowed_document_ids=self.allowed)
        options.update(kwargs)
        return validate_table_review_result(self.prescription,self.model,**options)

    def test_all_checks_bound_and_host_pages_returned(self):
        result=self.run_contract()
        self.assertEqual(result["verdict"],"合理")
        self.assertEqual(result["assessability"],"checked")
        self.assertEqual(result["checks"][0]["basis"][0]["page_no"],7)
        self.assertEqual(result["pharmacist_review_status"],"pending")
        self.assertEqual(result["medications"],self.prescription["medications"])

    def test_valid_unreasonable_has_priority_over_other_gaps(self):
        self.model["checks"][0]["verdict"]="不合理"
        self.model["checks"].pop()
        result=self.run_contract()
        self.assertEqual(result["verdict"],"不合理")
        self.assertEqual(result["checks"][-1]["verdict"],"需人工")

    def test_missing_basis_downgrades_unreasonable(self):
        self.model["checks"][0].update(verdict="不合理",basis=[])
        result=self.run_contract()
        self.assertEqual(result["verdict"],"需人工")
        self.assertIn("依据未核实",result["checks"][0]["gap_reasons"])

    def test_fake_ref_old_run_other_item_and_undelivered_quote(self):
        for change in ("ref","quote","item","run","catalog"):
            with self.subTest(change=change):
                model=deepcopy(self.model)
                delivery=self.delivery
                if change=="ref": self.model["checks"][0]["basis"][0]["source_ref"]="invented"
                if change=="quote": self.model["checks"][0]["basis"][0]["quote"]="未交付尾段。"
                if change=="item": delivery=GuidelineDelivery("synthetic-run","other-item",self.registry.registry_id,self.receipt.source_ref,self.delivery.text)
                if change=="run": delivery=GuidelineDelivery("old-run",self.prescription["item_key"],self.registry.registry_id,self.receipt.source_ref,self.delivery.text)
                result=self.run_contract(deliveries=() if change=="catalog" else (delivery,))
                self.assertEqual(result["verdict"],"需人工")
                self.model=model

    def test_fake_page_is_never_adopted(self):
        self.model["checks"][0]["basis"][0]["page_no"]=999
        result=self.run_contract()
        self.assertEqual(result["checks"][0]["basis"],[])
        self.assertEqual(result["verdict"],"需人工")

    def test_dimension_facts_cannot_be_replaced_by_unrelated_patient_cells(self):
        check=next(c for c in self.model["checks"] if c["check_key"]=="dose")
        dose_id=self.prescription["medications"][0]["cell_refs"]["dose"]["ref_id"]
        check["fact_refs"]=[r for r in check["fact_refs"] if r["ref_id"]!=dose_id]
        result=self.run_contract()
        self.assertEqual(result["verdict"],"需人工")
        self.assertIn("dimension_fact_binding_missing",next(c for c in result["checks"] if c["check_key"]=="dose")["gap_reasons"])

    def test_seed_and_wrong_origin_receipts_cannot_bind_guidelines(self):
        for origin,parse,projection in (("old-run","parse","projection"),("synthetic-run",None,None)):
            receipt=self.registry.mint(document_id="synthetic-guideline",document_name="合成指南",
                usage="formal_evidence",runtime_owner="workflow",chunk_id=f"other-{origin}-{parse}",page_no=8,
                parse_run_id=parse,projection_id=projection,excerpt="合成依据",origin_run_id=origin)
            with self.assertRaises(TableReviewProtocolError):
                bind_guideline_delivery(registry=self.registry,run_id="synthetic-run",
                    item_key=self.prescription["item_key"],source_ref=receipt.source_ref,
                    delivered_text="合成依据",allowed_document_ids=self.allowed)

    def test_cross_prescription_fact_and_medication_refs_downgrade(self):
        self.model["checks"][0]["fact_refs"]=[dict(ref_id="other-prescription-cell",quote="合成值")]
        self.model["checks"][0]["medication_ids"]=["other-prescription-drug"]
        result=self.run_contract()
        self.assertEqual(result["checks"][0]["verdict"],"需人工")

    def test_fact_quote_must_match_actual_cell(self):
        self.model["checks"][0]["fact_refs"][0]["quote"]="编造诊断"
        self.assertEqual(self.run_contract()["verdict"],"需人工")

    def test_non_ppi_is_skipped_without_model_or_receipts(self):
        self.prescription["ppi_medication_ids"]=[]
        result=validate_table_review_result(self.prescription,{},run_id="synthetic-run",
            registry=self.registry,deliveries=(),allowed_document_ids=self.allowed)
        self.assertEqual(result["execution_status"],"skipped_no_ppi")
        self.assertIsNone(result["verdict"])

    def test_no_diagnosis_and_indication_not_applicable_are_manual(self):
        self.prescription["fields"].pop("diagnoses")
        self.assertIn("diagnosis_missing",self.run_contract()["checks"][0]["gap_reasons"])
        self.model["checks"][0]["assessability"]="not_applicable"
        self.assertEqual(self.run_contract()["checks"][0]["verdict"],"需人工")

    def test_definite_diagnosis_cannot_be_omitted_and_vague_stays_manual(self):
        self.model["checks"].pop(0)
        self.assertEqual(self.run_contract()["checks"][0]["assessability"],"not_checked")
        self.model["checks"].insert(0,dict(check_key="indication",issue_type="indication",
            assessability="missing",verdict="需人工",reason="合成含糊诊断需要补充",
            recommendation="补充诊断",gap_reason="vague_diagnosis",
            medication_ids=self.prescription["ppi_medication_ids"],
            fact_refs=self.fact_claims,basis=[]))
        self.assertEqual(self.run_contract()["checks"][0]["verdict"],"需人工")

    def test_interactions_require_all_other_drugs_in_check(self):
        for key in ("duplicate","ddi_other","ddi_clopidogrel","diluent_admin"):
            check=next(c for c in self.model["checks"] if c["check_key"]==key)
            check["medication_ids"]=self.prescription["ppi_medication_ids"]
        result=self.run_contract()
        self.assertEqual(result["verdict"],"需人工")
        self.assertEqual(len(result["medications"]),2)

    def test_duration_uses_host_days_and_binds_all_input_cells(self):
        check=next(c for c in self.model["checks"] if c["check_key"]=="duration")
        ref=self.prescription["medications"][0]["cell_refs"]["quantity"]["ref_id"]
        check["fact_refs"]=[r for r in check["fact_refs"] if r["ref_id"]!=ref]
        result=self.run_contract()
        duration=next(c for c in result["checks"] if c["check_key"]=="duration")
        self.assertIn("supply_days_inputs_not_bound",duration["gap_reasons"])

    def test_supply_gap_and_guideline_conflict_require_manual(self):
        self.prescription["medications"][0]["supply_days"].update(status="gap",days=None,reason="unit_mismatch")
        self.model["checks"][0]["conflict"]=True
        self.assertEqual(self.run_contract()["verdict"],"需人工")

    def test_not_applicable_requires_reason_and_fact_and_core_cannot_opt_out(self):
        check=next(c for c in self.model["checks"] if c["check_key"]=="ddi_other")
        check.update(assessability="not_applicable",basis=[])
        self.assertEqual(self.run_contract()["verdict"],"合理")
        check["reason"]=""
        self.assertEqual(self.run_contract()["verdict"],"需人工")
        check["reason"]="合成无相互作用药"
        self.model["checks"][0]["assessability"]="not_applicable"
        self.assertEqual(self.run_contract()["verdict"],"需人工")

    def test_malformed_protocol_is_technical_failure(self):
        for key,value in (("check_key",["bad"]),("verdict","通过"),("issue_type","unknown"),("basis",{})):
            model=deepcopy(self.model)
            self.model["checks"][0][key]=value
            with self.subTest(key=key), self.assertRaises(TableReviewProtocolError):
                self.run_contract()
            self.model=model
        self.model["item_key"]="other-item"
        with self.assertRaises(TableReviewProtocolError):
            self.run_contract()

    def test_delivery_must_use_current_canonical_receipt_and_scope(self):
        with self.assertRaises(TableReviewProtocolError):
            bind_guideline_delivery(registry=self.registry,run_id="old-run",
                item_key=self.prescription["item_key"],source_ref=self.receipt.source_ref,
                delivered_text=self.delivery.text,allowed_document_ids=self.allowed)
        with self.assertRaises(TableReviewProtocolError):
            bind_guideline_delivery(registry=self.registry,run_id="synthetic-run",
                item_key=self.prescription["item_key"],source_ref=self.receipt.source_ref,
                delivered_text="parent context not delivered",allowed_document_ids=self.allowed)
        with self.assertRaises(TableReviewProtocolError):
            bind_guideline_delivery(registry=self.registry,run_id="synthetic-run",
                item_key=self.prescription["item_key"],source_ref=self.receipt.source_ref,
                delivered_text=self.delivery.text,allowed_document_ids=frozenset())

    def test_model_material_removes_identity_and_retains_other_drugs(self):
        material=build_judgement_material(self.prescription)
        text=json.dumps(material,ensure_ascii=False)
        self.assertNotIn("synthetic-person",text)
        self.assertNotIn("rx-0",text)
        self.assertNotIn("patient_id",text)
        self.assertNotIn("all_cells",text)
        self.assertEqual(len(material["medications"]),2)


class ContentTests(unittest.TestCase):
    def test_nested_alias_is_single_ppi_and_pcab_separate(self):
        for name in ("艾司奥美拉唑镁肠溶片","埃索美拉唑","esomeprazole", "esomeprazole capsule"):
            identity=identify_drug(name)
            self.assertEqual(identity["class"],"PPI")
            self.assertEqual(identity["canonical_name"],"艾司奥美拉唑")
        self.assertEqual(identify_drug("富马酸伏诺拉生片")["class"],"P-CAB")
        self.assertEqual(identify_drug("omeprazolelike")["class"],"other")
        self.assertEqual(identify_drug("PPI")["class"],"other")
        self.assertEqual(identify_drug("奥美拉唑+泮托拉唑")["class"],"ambiguous")

    def test_all_pages_are_unverified_leads_and_seven_documents_present(self):
        content=load_content()
        self.assertEqual(len(content["documents"]),7)
        self.assertEqual(content["clinical_status"],"draft_unverified_pages")
        for check in content["checks"]:
            for lead in check["page_leads"]:
                self.assertEqual(lead["status"],"lead_to_verify")
                self.assertFalse(lead["runtime_evidence"])
        self.assertEqual(content["prescription_quantity_basis"]["availability"],"not_in_confirmed_kb_list")
