import { Button, Table } from "antd";

export default function SkillsPage() {
  return (
    <main style={{ padding: 24 }}>
      <h2>Skill 管理</h2>
      <Button type="primary" style={{ marginBottom: 12 }}>新建 Skill</Button>
      <Table
        dataSource={[]}
        columns={[
          { title: "Skill", dataIndex: "skill_name" },
          { title: "Version", dataIndex: "version" },
          { title: "Status", dataIndex: "status" }
        ]}
      />
    </main>
  );
}
