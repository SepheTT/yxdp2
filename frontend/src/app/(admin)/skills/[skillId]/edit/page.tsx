import { Card } from "antd";

export default function SkillEditPage({ params }: { params: { skillId: string } }) {
  return (
    <main style={{ padding: 24 }}>
      <Card title={`编辑 Skill: ${params.skillId}`}>
        <p>预留：自然语言编辑、DSL 编译与校验结果。</p>
      </Card>
    </main>
  );
}
