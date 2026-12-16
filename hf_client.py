"""허깅페이스 호출 모듈 — LLM 채팅 · 이미지 생성 + 토큰 한도(429 · 402) 대응"""

import os
import time
from pathlib import Path

from dotenv import load_dotenv  # .env 읽는 도구
from huggingface_hub import InferenceClient
from huggingface_hub.errors import HfHubHTTPError

# 1. 이 파일 옆의 .env 에서 키를 읽는다 (키는 코드에 직접 쓰지 않음)
load_dotenv(Path(__file__).with_name(".env"))

HF_TOKEN = os.getenv("HF_TOKEN")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")  # 선택: 허깅페이스 크레딧 소진 시 대체 키

# 2. 모델 목록 — 앞에서부터 시도하고, 실패하면 다음 모델로 넘어간다 (대체 수단)
CHAT_MODELS = [
    "deepseek-ai/DeepSeek-V3.2",
    "meta-llama/Llama-3.3-70B-Instruct",
]
GROQ_MODEL = "llama-3.3-70b-versatile"

IMAGE_MODELS = [
    "black-forest-labs/FLUX.1-schnell",        # 빠르고 가벼움 (기본)
    "black-forest-labs/FLUX.1-dev",            # 고화질
    "stabilityai/stable-diffusion-xl-base-1.0",
]

RATE_LIMIT_WAIT = 3  # 429(rate limit) 일 때 기다렸다가 한 번 더 시도하는 시간(초)

client = InferenceClient(provider="auto", api_key=HF_TOKEN, timeout=120) if HF_TOKEN else None


class QuotaError(RuntimeError):
    """모든 모델 · 키가 한도 초과로 실패했을 때."""


def _status(e):
    """HfHubHTTPError 에서 HTTP 상태 코드를 꺼낸다."""
    resp = getattr(e, "response", None)
    return getattr(resp, "status_code", None)


def _with_limit_handling(call, models, label):
    """models 를 차례로 시도한다.
    - 429 (rate limit, 너무 자주 호출): RATE_LIMIT_WAIT 초 기다렸다가 같은 모델로 한 번 더 → 그래도 안 되면 다음 모델
    - 402 (크레딧 소진): 기다려도 소용없으므로 바로 다음 모델
    - 그 밖의 오류: 다음 모델
    성공하면 (결과, 사용한 모델) 을 돌려준다."""
    errors = []
    for model in models:
        for attempt in range(2):
            try:
                return call(model), model
            except HfHubHTTPError as e:
                status = _status(e)
                if status == 429 and attempt == 0:
                    time.sleep(RATE_LIMIT_WAIT)  # rate limit → 잠깐 쉬고 재시도
                    continue
                errors.append(f"{model}: {status or e}")
                break  # 402 · 재시도 실패 · 기타 → 다음 모델
            except Exception as e:  # 타임아웃 · 네트워크 오류 등
                errors.append(f"{model}: {e}")
                break
    raise QuotaError(f"{label} 실패 — " + " / ".join(errors))


def chat(messages, max_tokens, temperature=0.7):
    """LLM 답변을 받는다. 허깅페이스 모델 → (모두 실패 시) Groq 키 순서로 시도."""

    def call(model):
        res = client.chat.completions.create(
            model=model,
            messages=messages,
            max_tokens=max_tokens,      # 토큰 절약: 답변 길이 상한
            temperature=temperature,
        )
        return res.choices[0].message.content

    hf_error = None
    if client:
        try:
            return _with_limit_handling(call, CHAT_MODELS, "LLM")
        except QuotaError as e:
            hf_error = e

    # 대체 키: 허깅페이스가 모두 실패하면 Groq 로 전환
    if GROQ_API_KEY:
        from groq import Groq, RateLimitError

        try:
            res = Groq(api_key=GROQ_API_KEY).chat.completions.create(
                model=GROQ_MODEL, messages=messages, max_tokens=max_tokens, temperature=temperature
            )
            return res.choices[0].message.content, f"groq/{GROQ_MODEL}"
        except RateLimitError as e:
            raise QuotaError(f"허깅페이스와 Groq 모두 한도 초과(429)입니다. 잠시 후 다시 시도해 주세요. ({e})")

    raise QuotaError(str(hf_error or "HF_TOKEN 이 없습니다. .env 를 확인해 주세요."))


def draw(prompt):
    """이미지를 생성한다. FLUX.1-schnell → FLUX.1-dev → SDXL 순서로 시도. (PIL Image, 사용한 모델) 반환."""
    if not client:
        raise QuotaError("HF_TOKEN 이 없습니다. .env 를 확인해 주세요.")

    def call(model):
        return client.text_to_image(prompt, model=model, width=512, height=512)

    return _with_limit_handling(call, IMAGE_MODELS, "이미지 생성")
