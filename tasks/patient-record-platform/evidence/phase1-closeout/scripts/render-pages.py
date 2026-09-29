# 用法：python render-pages.py —— 把冻结 108 页原件渲染为 PNG（150dpi），写到 ~/.yxdp2/prp-closeout-review/<sample>/pNNN.png。
import fitz, pathlib, json
out = pathlib.Path.home() / '.yxdp2/prp-closeout-review'
src = {'s1': '/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/病历导出/山东省_济南市儿童医院_1217263_20260301.pdf',
       's2': '/Users/ryan/Downloads/病历/370283197605221824_49557184-0_590905_1_患者姓名.pdf',
       's3': '/Users/ryan/Downloads/病历/370283197605221824_49557184-y_124010052_1_患者姓名.pdf'}
for s, path in src.items():
    pages = sorted(int(p.stem[1:4]) for p in (out / s).glob('p*.content.json'))
    with fitz.open(path) as pdf:
        for n in pages:
            pdf[n - 1].get_pixmap(dpi=150).save(str(out / s / f'p{n:03d}.png'))
    print(s, len(pages))
