"""🕵️ AI 몽타주 스무고개 — 질문할수록 정답에 가까운 그림 힌트가 나오는 스무고개 게임 (Streamlit)

모드
- 🔍 몽타주 공개: 정답 몽타주 한 장이 확대 · 모자이크 · 흐림이 풀리며 점점 드러남
- 💡 연상 힌트:   정답과 연관된 장면 사진이 약한 힌트 → 노골적인 힌트 5단계로 공개됨

실행: python app.py   (또는 streamlit run app.py)
"""

import sys

import streamlit as st
from streamlit import runtime

from game import (
    AI_SECRET_MAX_TOKENS,
    CATEGORY_OPTIONS,
    RECENT_KEEP,
    SOURCES,
    ai_secret_system_prompt,
    category_check_prompt,
    parse_ai_secret,
    pick_category,
    GENERIC_WORDS,
    MAX_QUESTIONS,
    RANDOM_CATEGORY,
    answer_system_prompt,
    invalid_guess_reason,
    is_exact_guess,
    judge_system_prompt,
    montage_prompt,
    new_secret,
    parse_answer,
)
from hf_client import HF_TOKEN, QuotaError, chat, draw
from hints import HINT_MAX_TOKENS, HINT_STYLE, hint_level, hint_system_prompt, next_hint_in, parse_hints
from montage import CLEAR_AT, clarity, new_focus, reveal_view

MODES = ["🔍 몽타주 공개", "💡 연상 힌트"]

# 토큰 절약 설정
MAX_HISTORY_TURNS = 6     # 출제자 LLM 에게 넘기는 최근 질문 · 답변 쌍 개수 (오래된 기록은 잘라냄)
MAX_INPUT_CHARS = 100     # 질문 · 추측 입력 글자 수 제한
ANSWER_MAX_TOKENS = 80    # 예/아니요 답변 길이 상한
JUDGE_MAX_TOKENS = 3      # 정답 판정(YES/NO) 길이 상한

# python app.py 로 실행했을 때는 Streamlit 서버를 대신 켜 준다 (streamlit run app.py 와 같음)
if __name__ == "__main__" and not runtime.exists():
    from streamlit.web import cli as stcli

    sys.argv = ["streamlit", "run", __file__]
    sys.exit(stcli.main())

st.set_page_config(page_title="AI 몽타주 스무고개", page_icon="🕵️", layout="wide")


# ---------- 게임 상태 ----------
def make_secret(choice, source, recent):
    """출제 방식에 따라 비밀 정답을 만든다. AI 출제가 실패하면 기본 목록으로 대체. (정답, 안내 메시지) 반환."""
    if source == SOURCES[1]:
        category = pick_category(choice)
        try:
            text, _ = chat(
                [{"role": "system", "content": ai_secret_system_prompt(category, recent)},
                 {"role": "user", "content": "새 정답을 하나 출제해 줘."}],
                max_tokens=AI_SECRET_MAX_TOKENS,
                temperature=0.9,   # 다양한 정답이 나오도록 조금 높게
            )
            secret = parse_ai_secret(text, category, recent)
            if secret:
                # 카테고리 검증: 정답이 정말 이 카테고리에 속하는지 짧게 확인 (예: 음식에 '참새' 방지)
                verdict, _ = chat(
                    [{"role": "system", "content": category_check_prompt(category)},
                     {"role": "user", "content": secret["name"]}],
                    max_tokens=JUDGE_MAX_TOKENS,
                    temperature=0,
                )
                if verdict.strip().upper().startswith("YES"):
                    return secret, None
                note = f"AI 가 카테고리에 맞지 않는 정답을 골라 기본 목록에서 출제했어요."
            else:
                note = "AI 출제 형식이 맞지 않아 기본 목록에서 출제했어요."
        except QuotaError:
            note = "AI 출제가 한도 초과로 실패해 기본 목록에서 출제했어요."
        return new_secret(category, recent), ("info", note)
    return new_secret(choice, recent), None


def start_game(choice, mode, source):
    recent = st.session_state.get("recent", [])
    secret, note = make_secret(choice, source, recent)
    st.session_state.update(
        choice=choice,     # 화면에서 고른 카테고리 (전체 랜덤 포함)
        mode=mode,
        source=source,     # 출제 방식 (기본 목록 / AI 출제)
        secret=secret,
        recent=(recent + [secret["name"]])[-RECENT_KEEP:],  # 최근 정답 (반복 출제 방지)
        log=[],            # [{"q": 질문, "kind": yes/no/unknown/guess, "text": 화면용 답, "raw": LLM 원문}]
        base=None,         # [몽타주 공개] 정답 몽타주 원본 (게임당 한 장)
        base_model="",
        focus=new_focus(), # [몽타주 공개] 처음 확대해서 보여 줄 지점
        hints=None,        # [연상 힌트] [(영어 프롬프트, 한국어 힌트)] 5단계
        hint_images={},    # [연상 힌트] 단계 → 이미지 (필요할 때만 생성)
        answer_image=None, # [연상 힌트] 정답 공개용 사진 (게임이 끝날 때만 생성)
        status="playing",  # playing / win / lose
        flash=[note] if note else [],  # 다시 그린 뒤에도 보여 줄 안내 · 오류 메시지
        celebrated=False,
    )


if "secret" not in st.session_state:
    start_game(CATEGORY_OPTIONS[0], MODES[0], SOURCES[0])

S = st.session_state


def used():
    return len(S.log)


def hints_text():
    """'예/아니요'로 확인된 단서 목록."""
    lines = [f"- {h['q']} → {'예' if h['kind'] == 'yes' else '아니요'}" for h in S.log if h["kind"] in ("yes", "no")]
    return "\n".join(lines) or "- (아직 단서 없음)"


# ---------- 그림 준비 (실패해도 게임은 계속) ----------
def ensure_montage():
    """[몽타주 공개] 정답 몽타주 원본이 없으면 한 장 그린다."""
    if S.base is not None:
        return
    try:
        S.base, S.base_model = draw(montage_prompt(S.secret))
    except QuotaError as e:
        S.flash.append(("warning", f"몽타주를 그리지 못했어요 (한도 초과). 다음 질문 때 다시 시도할게요.\n\n{e}"))


def ensure_hints(level):
    """[연상 힌트] 힌트 사다리(5단계)를 한 번 만들고, level 단계까지의 사진 중 없는 것만 그린다."""
    if level <= 0:
        return
    if S.hints is None:
        try:
            text, _ = chat(
                [{"role": "system", "content": hint_system_prompt(S.secret)},
                 {"role": "user", "content": "힌트 5단계를 만들어 줘."}],
                max_tokens=HINT_MAX_TOKENS,
                temperature=0.8,
            )
        except QuotaError:
            text = ""  # LLM 이 안 되면 기본 힌트 사다리 사용
        S.hints = parse_hints(text, S.secret)
    for lv in range(1, level + 1):
        if lv in S.hint_images:
            continue
        try:
            S.hint_images[lv] = draw(f"{S.hints[lv - 1][0]}, {HINT_STYLE}")[0]
        except QuotaError as e:
            S.flash.append(("warning", f"힌트 {lv} 사진을 그리지 못했어요 (한도 초과). 다음 질문 때 다시 시도할게요.\n\n{e}"))
            break


def ensure_answer_image():
    """[연상 힌트] 정답 공개용 사진 (힌트에는 정답 전체가 나오지 않으므로 끝날 때 따로 그린다)."""
    if S.answer_image is not None:
        return
    try:
        S.answer_image = draw(f"{S.secret['english']}, clear full view, centered, {HINT_STYLE}")[0]
    except QuotaError:
        pass


def prepare_pictures(final=False):
    """모드에 맞춰 지금 필요한 그림을 준비한다. final=True 면 정답 공개용."""
    if S.mode == MODES[0]:
        ensure_montage()
    elif final:
        ensure_answer_image()
    else:
        ensure_hints(hint_level(used()))


# ---------- 게임 진행 ----------
def finish(status):
    S.status = status
    prepare_pictures(final=True)


def check_end():
    if S.status == "playing" and used() >= MAX_QUESTIONS:
        finish("lose")


def ask_question(q):
    q = q.strip()[:MAX_INPUT_CHARS]

    # 채팅창에 정답 이름을 바로 입력한 경우 → 정답 처리 (LLM 호출 생략)
    if is_exact_guess(S.secret, q):
        S.log.append({"q": q, "kind": "guess", "text": "🎉 정답이에요! 사건 해결이군요.", "raw": ""})
        finish("win")
        return

    # 출제자 LLM: system + 최근 기록만 (토큰 절약)
    messages = [{"role": "system", "content": answer_system_prompt(S.secret)}]
    for h in S.log[-MAX_HISTORY_TURNS:]:
        if h["raw"]:
            messages += [{"role": "user", "content": h["q"]}, {"role": "assistant", "content": h["raw"]}]
    messages.append({"role": "user", "content": q})

    raw, _ = chat(messages, max_tokens=ANSWER_MAX_TOKENS, temperature=0.2)
    kind, text = parse_answer(raw)
    S.log.append({"q": q, "kind": kind, "text": text, "raw": raw})
    prepare_pictures()
    check_end()


def submit_guess(guess):
    guess = guess.strip()[:MAX_INPUT_CHARS]
    reason = invalid_guess_reason(guess)
    if reason:  # 질문 · 범주 단어는 추측으로 치지 않음 (LLM 호출도 안 함 → 토큰 절약)
        S.flash.append(("warning", reason))
        return
    correct = is_exact_guess(S.secret, guess)
    if not correct:  # 표기가 다를 수 있으니 엄격한 LLM 심판에게 한 번 더 확인
        verdict, _ = chat(
            [{"role": "system", "content": judge_system_prompt(S.secret)},
             {"role": "user", "content": guess}],
            max_tokens=JUDGE_MAX_TOKENS,
            temperature=0,
        )
        correct = verdict.strip().upper().startswith("YES") and guess.replace(" ", "") not in GENERIC_WORDS
    S.log.append({
        "q": f"정답 추측: {guess}", "kind": "guess",
        "text": "🎉 정답이에요! 사건 해결이군요." if correct else "❌ 땡! 아쉽지만 범인이 아니에요.",
        "raw": "",
    })
    if correct:
        finish("win")
    else:
        prepare_pictures()  # 추측도 1회로 세므로 다음 힌트가 열릴 수 있음
        check_end()


# ---------- 사이드바 ----------
with st.sidebar:
    st.header("🕵️ 수사 설정")
    choice = st.selectbox("카테고리", CATEGORY_OPTIONS, index=CATEGORY_OPTIONS.index(S.choice))
    mode = st.radio(
        "힌트 모드", MODES, index=MODES.index(S.mode),
        captions=["정답 몽타주 한 장이 점점 선명해져요", "연관된 사진이 약한 힌트 → 노골적인 힌트로"],
    )
    source = st.radio(
        "출제 방식", SOURCES, index=SOURCES.index(S.source), horizontal=True,
        help="기본 목록: 미리 정한 40개 중에서 출제 / AI 출제: LLM 이 매번 새로운 정답을 출제 (실패하면 기본 목록)",
    )
    if st.button("🔄 새 사건 시작", width="stretch") or choice != S.choice or mode != S.mode or source != S.source:
        with st.spinner("새 사건을 준비하는 중…"):
            start_game(choice, mode, source)
        st.rerun()

    st.progress(used() / MAX_QUESTIONS, text=f"질문 {used()} / {MAX_QUESTIONS}")
    if S.mode == MODES[0]:
        st.progress(clarity(used()), text=f"몽타주 선명도 {clarity(used()):.0%}")
    else:
        st.progress(hint_level(used()) / 5, text=f"힌트 {hint_level(used())} / 5 공개")
    st.subheader("🗂️ 확인된 단서")
    st.markdown(hints_text())
    st.divider()
    if S.mode == MODES[0]:
        st.caption(f"질문 · 추측 모두 1회로 셉니다. 질문할수록 몽타주가 선명해지고, {CLEAR_AT}번째에 완전히 공개돼요.")
    else:
        st.caption("질문 · 추측 모두 1회로 셉니다. 질문 1 · 5 · 9 · 13 · 17번째에 힌트 사진이 하나씩 열려요.")
    if not HF_TOKEN:
        st.error(".env 에 HF_TOKEN 이 없습니다. README 의 'HF 토큰 설정'을 확인하세요.")

# ---------- 본문 ----------
st.title("🕵️ AI 몽타주 스무고개")
target = "무언가 하나를 (카테고리도 비밀!)" if S.choice == RANDOM_CATEGORY else f"**{S.secret['category']}** 하나를"
mode_desc = (
    "처음엔 몽타주의 일부분만 흐릿하게 보이지만, 질문할 때마다 조금씩 드러나요."
    if S.mode == MODES[0]
    else "질문하다 보면 정답과 연관된 힌트 사진이 하나씩 열려요. 뒤로 갈수록 힌트가 노골적이에요."
)
by = "🤖 AI 출제위원이 고른 " if S.source == SOURCES[1] else ""
st.caption(f"수사반장이 {by}{target} 숨겼어요. {mode_desc} 최대한 적은 질문으로 맞혀 보세요!")

for level, msg in S.flash:   # 직전 동작에서 생긴 안내 · 오류를 한 번 보여 주고 지운다
    getattr(st, level)(msg)
S.flash = []

col_img, col_chat = st.columns([1, 1], gap="large")

with col_img:
    if S.status != "playing":
        # ----- 정답 공개 -----
        st.subheader(f"🎉 사건 해결! ({used()}번 만에)" if S.status == "win" else "🚨 수사 실패…")
        st.markdown(f"### 정답은 **{S.secret['name']}** 이었어요")
        final = S.base if S.mode == MODES[0] else S.answer_image
        if final is not None:
            st.image(final, caption=f"정답: {S.secret['name']}", width="stretch")
        if S.mode == MODES[1] and S.hint_images:
            with st.expander("🧩 이번 게임의 힌트 다시 보기"):
                lvs = sorted(S.hint_images)
                for col, lv in zip(st.columns(len(lvs)), lvs):
                    col.image(S.hint_images[lv], caption=f"힌트 {lv} · {S.hints[lv - 1][1]}", width="stretch")
        if S.status == "win" and not S.celebrated:
            st.balloons()
            S.celebrated = True

    elif S.mode == MODES[0]:
        # ----- 🔍 몽타주 공개 -----
        if S.base is not None:
            view = reveal_view(S.base, used(), S.focus)
            st.image(view, caption=f"질문 {used()}개 · 선명도 {clarity(used()):.0%}", width="stretch")
            if used() > 1:
                with st.expander("🧩 몽타주 공개 과정"):
                    steps = sorted({1, used() // 3, (used() * 2) // 3, used()} - {0})
                    for col, n in zip(st.columns(len(steps)), steps):
                        col.image(reveal_view(S.base, n, S.focus), caption=f"질문 {n}", width="stretch")
        else:
            st.info("🖼️ 첫 질문을 하면 몽타주가 아주 흐릿하게 나타나요.\n\n예) `살아 있어요?` `손에 들 수 있어요?`")

    else:
        # ----- 💡 연상 힌트 -----
        shown = [lv for lv in range(1, hint_level(used()) + 1) if lv in S.hint_images]
        if shown:
            lv = shown[-1]
            st.image(S.hint_images[lv], caption=f"💡 힌트 {lv}/5 · {S.hints[lv - 1][1]}", width="stretch")
            left_q = next_hint_in(used())
            st.caption(f"다음 힌트까지 질문 {left_q}번" if left_q else "모든 힌트가 공개됐어요!")
            if len(shown) > 1:
                with st.expander(f"🧩 지금까지의 힌트 ({len(shown)}장)"):
                    for col, lv in zip(st.columns(len(shown)), shown):
                        col.image(S.hint_images[lv], caption=f"힌트 {lv}", width="stretch")
        else:
            st.info("💡 첫 질문을 하면 첫 번째 힌트 사진이 열려요.\n\n힌트는 질문 1 · 5 · 9 · 13 · 17번째에 하나씩 공개돼요. 처음엔 아주 모호하고, 뒤로 갈수록 정답에 가까워져요.")

    if S.status == "playing":
        with st.form("guess", clear_on_submit=True):
            guess = st.text_input("🔎 정답 추측", placeholder="정답 이름만 입력 (예: 고양이)")
            if st.form_submit_button("범인은 바로…!", width="stretch") and guess.strip():
                try:
                    with st.spinner("심판이 확인하는 중…"):
                        submit_guess(guess)
                except QuotaError as e:
                    S.flash.append(("error", f"지금은 판정할 수 없어요 (한도 초과). 잠시 후 다시 시도해 주세요.\n\n{e}"))
                st.rerun()

with col_chat:
    st.subheader("💬 수사 기록")
    with st.chat_message("assistant", avatar="🕵️"):
        st.write("어서 와요, 형사님. 예/아니요로 답할 수 있는 질문만 받겠어요.")
    for h in S.log:
        with st.chat_message("user"):
            st.write(h["q"])
        badge = {"yes": "🟢 예", "no": "🔴 아니요", "unknown": "🟡 애매해요", "guess": ""}[h["kind"]]
        with st.chat_message("assistant", avatar="🕵️"):
            st.write(f"**{badge}** {h['text']}" if badge else h["text"])

if S.status == "playing":
    q = st.chat_input(f"예/아니요 질문을 입력하세요 (남은 기회 {MAX_QUESTIONS - used()}번)", max_chars=MAX_INPUT_CHARS)
    if q:
        try:
            with st.spinner("수사반장이 답하는 중… (그림이 새로 열릴 때는 조금 더 걸려요)"):
                ask_question(q)
        except QuotaError as e:
            S.flash.append(("error", f"지금은 답할 수 없어요 (한도 초과). 잠시 후 다시 시도해 주세요.\n\n{e}"))
        st.rerun()
