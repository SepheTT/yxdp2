import { Card, Tag } from "antd";

export default function ReviewDetailPage({ params }: { params: { runId: string } }) {
  return (
    <main style={{ padding: 24 }}>
      <Card title={`点评详情 ${params.runId}`}>
        <p>这里展示结论、证据锚点和审计信息。</p>
        <Tag color="green">status: success</Tag>
        <Tag color="blue">final_outcome: normal</Tag>
      </Card>
    </main>
  );
}
