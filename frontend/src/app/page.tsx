import Link from "next/link";

export default function HomePage() {
  return (
    <main style={{ padding: 24 }}>
      <h1>Pharmacy Review MVP</h1>
      <ul>
        <li><Link href="/reviews/new">新建点评</Link></li>
        <li><Link href="/reviews">点评记录</Link></li>
        <li><Link href="/skills">Skill 管理</Link></li>
      </ul>
    </main>
  );
}
