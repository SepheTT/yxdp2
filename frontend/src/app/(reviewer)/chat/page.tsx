"use client";

export default function ChatIndexPage() {
  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        height: "100%",
        color: "#9a9a95",
        gap: 12,
      }}
    >
      <div style={{ fontSize: 48, opacity: 0.3 }}>💬</div>
      <div style={{ fontSize: 16 }}>选择一个对话或新建对话开始</div>
      <div style={{ fontSize: 13, maxWidth: 320, textAlign: "center", lineHeight: 1.6 }}>
        试试问我临床指南、知识文档等问题
      </div>
    </div>
  );
}
