# Medical Dictionary Raw Sources

不进 git（见 `.gitignore`）。原始来源较大（~27 MB）且部分数据有版权要求。

## 5 份源文件（手工放置）

| 文件 | 来源 | 类 |
|---|---|---|
| `dict_icd10.csv` | ICD-10 国家临床版 | disease |
| `2025药品目录.xlsx` | 2025 国家医保药品目录 | drug + 中药饮片 |
| `data_processed1.xlsx` | 2025 医保药品 ⨝ 注册库 | drug 别名映射 |
| `ICD-9-CM3医保代码.xlsx` | ICD-9-CM3 医保版 | procedure |
| `symptoms_merged.json` | 临床症状结构化数据 | symptom + body_part |
| `07_symptoms.dict` | 同上配套的 jieba userdict | symptom 补漏 |

## 跑脚本

```
python scripts/build_medical_dictionary.py
```

输出在 `scripts/output/medical_dict/`。
