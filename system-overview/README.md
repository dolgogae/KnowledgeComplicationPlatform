# Group Brain System Overview

현재 Group Brain MVP의 목적, 데이터 흐름, 지식 모델, retrieval/AI 구성, 권한 정책과 테스트
시나리오를 설명하는 독립형 정적 페이지입니다.

## Build

저장소 루트에 설치된 Tailwind CSS 4와 PostCSS를 사용합니다.

```bash
cd system-overview
npm run build
```

## Preview

```bash
cd system-overview
npm run serve
```

브라우저에서 `http://localhost:4173`을 엽니다. 빌드된 `tailwind.css`가 함께 포함되므로
`index.html`을 직접 열어도 페이지를 확인할 수 있습니다. Google Fonts만 네트워크에서 불러옵니다.
