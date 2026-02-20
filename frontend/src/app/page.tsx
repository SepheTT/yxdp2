import Link from "next/link";
import { Card, Col, Row } from "antd";

export default function HomePage() {
  return (
    <main style={{ padding: 24 }}>
      <h1>Pharmacy Review MVP · Phase 1</h1>
      <Row gutter={[16, 16]}>
        <Col xs={24} md={12} lg={8}>
          <Card title="用户端">
            <p>
              <Link href="/reviews/new">新建点评</Link>
            </p>
            <p>
              <Link href="/reviews">点评记录</Link>
            </p>
          </Card>
        </Col>
        <Col xs={24} md={12} lg={8}>
          <Card title="管理端">
            <p>
              <Link href="/skills">Skill 管理</Link>
            </p>
            <p>
              <Link href="/kb">知识库管理</Link>
            </p>
            <p>
              <Link href="/sandbox">沙箱试跑</Link>
            </p>
            <p>
              <Link href="/releases">发布中心</Link>
            </p>
            <p>
              <Link href="/audits">运行审计</Link>
            </p>
          </Card>
        </Col>
      </Row>
    </main>
  );
}
