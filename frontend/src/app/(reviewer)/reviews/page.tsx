import { Table } from "antd";

const data = [
  {
    key: "demo-run",
    run_id: "demo-run",
    case_name: "示例病历",
    status: "success",
    final_outcome: "normal"
  }
];

export default function ReviewListPage() {
  return (
    <main style={{ padding: 24 }}>
      <h2>点评记录</h2>
      <Table
        dataSource={data}
        columns={[
          { title: "Run ID", dataIndex: "run_id" },
          { title: "病例", dataIndex: "case_name" },
          { title: "状态", dataIndex: "status" },
          { title: "结果", dataIndex: "final_outcome" }
        ]}
        pagination={false}
      />
    </main>
  );
}
