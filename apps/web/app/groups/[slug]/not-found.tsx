import Link from "next/link";

export default function GroupNotFound() {
  return (
    <main id="main-content" className="not-found">
      <p className="section-label">404 / UNMAPPED TERRITORY</p>
      <h1>아직 컴파일되지 않은 지도입니다.</h1>
      <p>공개 Group Brain 디렉터리에서 탐색 가능한 지도를 골라주세요.</p>
      <Link className="button button-dark" href="/">공개 지도 돌아가기</Link>
    </main>
  );
}
