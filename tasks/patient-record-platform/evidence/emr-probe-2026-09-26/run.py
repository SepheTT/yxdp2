import json, sys, time, dataclasses
from pathlib import Path
sys.path.insert(0, "/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend")
from app.parsing.pdf_router import parse_pdf_routed
OUT = Path(__file__).parent
samples_all = {"s3": "/Users/ryan/Downloads/病历/370283197605221824_49557184-y_124010052_1_患者姓名.pdf", "s1": "/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/病历导出/山东省_济南市儿童医院_1217263_20260301.pdf",
           "s2": "/Users/ryan/Downloads/病历/370283197605221824_49557184-0_590905_1_患者姓名.pdf"}
strategy = sys.argv[1]
samples = {k: v for k, v in samples_all.items() if k in (sys.argv[2:] or samples_all)}
for key, p in samples.items():
    t = time.time()
    r = parse_pdf_routed(Path(p), parse_strategy=strategy, vlm_page_limit_mode="fail")
    d = dataclasses.asdict(r)
    d["elapsed_s"] = round(time.time() - t, 1)
    (OUT / f"{key}_{strategy}.json").write_text(json.dumps(d, ensure_ascii=False, indent=1, default=str))
    print(key, strategy, r.parse_status, "pages", r.total_pages, "ocr", r.ocr_pages, "failed", r.parse_failed_pages, "sources", r.parse_sources, "chars", len(r.text), "t", d["elapsed_s"], flush=True)
