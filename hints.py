"""💡 연상 힌트 모드 — 정답과 연관된 장면을 '약한 힌트 → 노골적인 힌트' 5단계로 만든다."""

import re

HINT_AT = [1, 5, 9, 13, 17]   # 이 질문 수에 도달할 때마다 힌트 한 단계씩 공개 (뒤로 갈수록 노골적)
HINT_MAX_TOKENS = 450         # 힌트 사다리 생성 답변 길이 상한
HINT_STYLE = "photorealistic photo, natural light, high quality, no text"


def hint_level(used):
    """질문 수 → 지금 공개된 힌트 단계 (0 = 아직 없음, 1~5)."""
    return sum(1 for n in HINT_AT if used >= n)


def next_hint_in(used):
    """다음 힌트까지 남은 질문 수 (모두 공개됐으면 None)."""
    for n in HINT_AT:
        if used < n:
            return n - used
    return None


def hint_system_prompt(secret):
    return f"""너는 '힌트 설계사'야. 스무고개 정답을 쉽게 들키지 않으면서 조금씩 좁혀 가는 연상 사진 힌트 5단계를 설계한다.
정답: {secret['name']} ({secret['english']}), 카테고리: {secret['category']}

말투 · 형식: 설명 없이 정확히 5줄만 쓴다. 각 줄은 "영어 이미지 프롬프트 | 한국어 힌트 한 문장" 형식이다.
- 한국어 힌트는 수수께끼처럼 돌려 말하는 존댓말(~해요, ~일지도 몰라요)로, 20자 안팎으로 짧게 쓴다.

규칙 (난이도: 1줄은 거의 알 수 없을 만큼 어렵게, 5줄도 바로 정답이 보이지는 않게):
1. 색감 · 분위기만 담은 추상적인 장면 (정답과 관련된 색 · 계절 · 날씨 정도만, 장소를 특정할 수 없게)
2. 정답과 '한 다리 건너' 연상되는 물건 하나 (정답을 바로 떠올리게 하는 대표 물건은 쓰지 않는다)
3. 정답의 재료 · 질감 · 무늬를 무엇인지 알기 어려울 만큼 극단적으로 확대한 클로즈업
4. 정답이 남긴 흔적이나 정답 주변 환경 (발자국, 사용한 흔적, 정답이 있던 자리 등) — 정답 자체는 보이지 않게
5. 정답의 일부분만 보이는 사진 (전체 모습은 화면 밖으로 잘리게)

금지:
- 1~3줄에는 정답의 가장 유명한 상징 · 대표 장소를 쓰지 않는다. (예: 코끼리-서커스 · 사바나, 펭귄-남극 · 빙하, 피자-이탈리아, 소방관-불)
- 1~4줄의 영어 프롬프트와 모든 줄의 한국어 힌트에는 정답 단어(한국어 · 영어 · 동의어)를 절대 쓰지 않는다.
- 1~2줄의 한국어 힌트에는 카테고리나 생김새를 직접 말하지 않는다.
- 이미지 안에 글자를 넣지 않는다."""


def _leaks(text, secret):
    """정답 단어가 들어 있는지 검사 (한국어 이름 · 다른 이름 · 영어 핵심 단어)."""
    t = text.lower().replace(" ", "")
    words = [a.replace(" ", "") for a in secret["aliases"]]
    words += [w for w in re.findall(r"[a-z]+", secret["english"].lower()) if len(w) > 3]
    return any(w.lower() in t for w in words)


def _fallback(secret):
    """LLM 이 실패하거나 형식을 어기면 쓰는 기본 힌트 사다리 (1~4단계는 정답 단어 없이)."""
    x = secret["english"]
    return [
        ("abstract soft color field with gentle gradients and haze, minimal, dreamy", "색깔에서 느껴지는 게 있나요?"),
        ("a single ordinary object on an empty wooden table, soft shadow, minimal still life", "이것과 어딘가 이어져 있어요."),
        ("extreme macro photograph of an unidentifiable surface texture, shallow depth of field", "아주아주 가까이에서 본 모습이에요."),
        ("an empty place with subtle traces left behind, quiet scene, nobody there", "방금 여기 무언가 있었어요."),
        (f"extreme close-up of only a small part of {x}, most of it cropped out of frame", "일부분만 살짝 보여 드릴게요."),
    ]


def _strip_answer(text, secret):
    """영어 프롬프트에서 정답 단어만 지운다 (나머지 연상 정보는 살림)."""
    words = [w for w in re.findall(r"[a-z]+", secret["english"].lower()) if len(w) > 3]
    words += [a for a in secret["aliases"]]
    for w in words:
        text = re.sub(re.escape(w) + r"s?", "something", text, flags=re.IGNORECASE)
    return text


def parse_hints(text, secret):
    """LLM 답변 5줄 → [(영어 프롬프트, 한국어 힌트)] 5개.
    - 형식이 틀린 줄은 기본값으로 바꾼다.
    - 1~4단계 프롬프트에 정답 단어가 있으면 그 단어만 지우고, 한국어 힌트에 정답이 새면 기본 문장으로 바꾼다."""
    fallback = _fallback(secret)
    lines = [ln.strip() for ln in (text or "").splitlines() if "|" in ln]
    hints = []
    for i in range(5):
        if i < len(lines):
            prompt, caption = (part.strip() for part in lines[i].split("|", 1))
            prompt = re.sub(r"^\s*\d+[.)]\s*", "", prompt)  # 앞 번호 제거
            if prompt and caption:
                if i < 4 and _leaks(prompt, secret):   # 5단계 프롬프트만 정답 단어 허용
                    prompt = _strip_answer(prompt, secret)
                if _leaks(caption, secret):
                    caption = fallback[i][1]
                hints.append((prompt, caption))
                continue
        hints.append(fallback[i])
    return hints
