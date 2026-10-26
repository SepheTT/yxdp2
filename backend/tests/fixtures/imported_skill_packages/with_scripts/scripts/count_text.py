import sys

text = sys.stdin.read()
paragraphs = [p for p in text.split("\n\n") if p.strip()]
print(f"字数：{len(text.replace(chr(10), ''))}，段落数：{len(paragraphs)}")
