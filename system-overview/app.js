const nodeDetails = {
  alice: {
    kicker: "PRIVATE SOURCE / ACTIVE",
    description: "원본 Vault는 Alice에게 남고, 승인된 revision의 파생 지식만 Group Brain에 포함됩니다.",
  },
  bob: {
    kicker: "CONFLICTING SOURCE",
    description: "Java 21 주장은 Java 17 주장과 충돌하지만 삭제되지 않고 양쪽 Evidence와 함께 보존됩니다.",
  },
  compiler: {
    kicker: "KNOWLEDGE COMPILER",
    description: "parse부터 provenance validation까지 8단계를 거쳐 재현 가능한 지식 artifact를 만듭니다.",
  },
  brain: {
    kicker: "IMMUTABLE VERSION",
    description: "검증에 성공한 버전은 수정되지 않으며 트랜잭션으로 live pointer만 새 버전으로 이동합니다.",
  },
  answer: {
    kicker: "VERSION-PINNED ANSWER",
    description: "질의 시작 시 고정된 version과 policy 안에서 허용되는 Evidence만 citation으로 사용합니다.",
  },
};

const modelDetails = {
  entity: {
    number: "01 / 04",
    type: "ENTITY",
    name: "Entity",
    description: "사람, 기술, 시스템처럼 여러 문서에서 같은 대상을 하나의 식별 가능한 개념으로 연결합니다.",
    example: "Java Runtime · Kubernetes · PostgreSQL",
  },
  claim: {
    number: "02 / 04",
    type: "CLAIM",
    name: "Claim",
    description: "주어·관계·목적어로 정규화된 검증 가능한 명제입니다. Bayesian confidence와 freshness를 가집니다.",
    example: "서비스 A · requires · Java 17",
  },
  evidence: {
    number: "03 / 04",
    type: "EVIDENCE",
    name: "Evidence",
    description: "Claim을 지지하거나 반박하는 실제 원문 quote입니다. Vault revision, path, heading, line 범위를 보존합니다.",
    example: "alice-vault / runbook.md / Runtime / L42–44",
  },
  conflict: {
    number: "04 / 04",
    type: "CONFLICT SET",
    name: "ConflictSet",
    description: "같은 subject·predicate에 호환되지 않는 object가 있을 때 양쪽 Claim과 Evidence를 하나의 충돌 집합에 보존합니다.",
    example: "Java 17 ↔ Java 21 · unresolved",
  },
};

const pipelineMessages = [
  "Markdown 구조와 정확한 source span을 읽는 중…",
  "외부 embedding을 생성하고 pgvector 공간에 배치하는 중…",
  "Entity·Claim·Evidence 후보와 entailment를 추출하는 중…",
  "복제 문서를 independent source cluster로 묶는 중…",
  "동일 subject·predicate의 비호환 object를 비교하는 중…",
  "Knowledge DNA, health, activation graph를 계산하는 중…",
  "quote, provenance, policy epoch, citation을 검증하는 중…",
  "READY — immutable version checksum 5e8b…77b0",
];

const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function updateScrollProgress() {
  const scrollable = document.documentElement.scrollHeight - window.innerHeight;
  const progress = scrollable > 0 ? (window.scrollY / scrollable) * 100 : 0;
  document.querySelector("#scroll-progress").style.width = `${progress}%`;
}

function setupReveal() {
  const revealItems = document.querySelectorAll(".reveal");
  if (reducedMotion || !("IntersectionObserver" in window)) {
    revealItems.forEach((item) => item.classList.add("visible"));
    return;
  }

  const observer = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        entry.target.classList.add("visible");
        observer.unobserve(entry.target);
      });
    },
    { threshold: 0.13 },
  );

  revealItems.forEach((item) => observer.observe(item));
}

function setupNavigation() {
  const menuButton = document.querySelector("#menu-button");
  const navigation = document.querySelector("#primary-navigation");
  const navigationLinks = [...navigation.querySelectorAll("a")];
  const sections = navigationLinks
    .map((link) => document.querySelector(link.getAttribute("href")))
    .filter(Boolean);

  menuButton.addEventListener("click", () => {
    const open = menuButton.getAttribute("aria-expanded") === "true";
    menuButton.setAttribute("aria-expanded", String(!open));
    navigation.classList.toggle("open", !open);
    menuButton.querySelector(".sr-only").textContent = open ? "메뉴 열기" : "메뉴 닫기";
  });

  navigationLinks.forEach((link) => {
    link.addEventListener("click", () => {
      menuButton.setAttribute("aria-expanded", "false");
      navigation.classList.remove("open");
    });
  });

  if (!("IntersectionObserver" in window)) return;
  const sectionObserver = new IntersectionObserver(
    (entries) => {
      const current = entries
        .filter((entry) => entry.isIntersecting)
        .sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
      if (!current) return;
      navigationLinks.forEach((link) => {
        link.classList.toggle("active", link.getAttribute("href") === `#${current.target.id}`);
      });
    },
    { rootMargin: "-20% 0px -65%", threshold: [0, 0.2, 0.5] },
  );
  sections.forEach((section) => sectionObserver.observe(section));
}

function setupTopology() {
  const nodes = document.querySelectorAll("[data-node]");
  const kicker = document.querySelector("#node-kicker");
  const description = document.querySelector("#node-description");

  nodes.forEach((node) => {
    node.addEventListener("click", () => {
      const detail = nodeDetails[node.dataset.node];
      nodes.forEach((item) => item.classList.remove("active"));
      node.classList.add("active");
      kicker.textContent = detail.kicker;
      description.textContent = detail.description;
    });
  });
}

function setupModel() {
  const layers = document.querySelectorAll("[data-model]");
  const fields = {
    number: document.querySelector("#model-number"),
    type: document.querySelector("#model-type"),
    name: document.querySelector("#model-name"),
    description: document.querySelector("#model-description"),
    example: document.querySelector("#model-example"),
  };

  layers.forEach((layer) => {
    layer.addEventListener("click", () => {
      const detail = modelDetails[layer.dataset.model];
      layers.forEach((item) => item.classList.remove("active"));
      layer.classList.add("active");
      Object.entries(fields).forEach(([key, element]) => {
        element.textContent = detail[key];
      });
    });
  });
}

function setupPipeline() {
  const button = document.querySelector("#run-pipeline");
  const stages = [...document.querySelectorAll("#pipeline li")];
  const log = document.querySelector("#pipeline-log");
  let running = false;

  button.addEventListener("click", async () => {
    if (running) return;
    running = true;
    button.disabled = true;
    button.innerHTML = "COMPILING <span>•••</span>";
    stages.forEach((stage) => stage.classList.remove("running", "done"));

    for (const [index, stage] of stages.entries()) {
      stage.classList.add("running");
      log.textContent = pipelineMessages[index];
      await new Promise((resolve) => window.setTimeout(resolve, reducedMotion ? 15 : 380));
      stage.classList.remove("running");
      stage.classList.add("done");
    }

    button.disabled = false;
    button.innerHTML = "PIPELINE 재생 <span>↻</span>";
    running = false;
  });
}

function setupSignalBoard() {
  const board = document.querySelector(".signal-board");
  if (reducedMotion || !("IntersectionObserver" in window)) {
    board.classList.add("visible");
    return;
  }
  const observer = new IntersectionObserver(
    ([entry]) => {
      if (!entry.isIntersecting) return;
      board.classList.add("visible");
      observer.disconnect();
    },
    { threshold: 0.35 },
  );
  observer.observe(board);
}

window.addEventListener("scroll", updateScrollProgress, { passive: true });
updateScrollProgress();
setupReveal();
setupNavigation();
setupTopology();
setupModel();
setupPipeline();
setupSignalBoard();
