import time
from google import genai


def call_gemini_with_fallback(
    api_key: str,
    prompt: str,
    models: list[str] | None = None,
    max_retries_per_model: int = 2,
    base_delay_sec: float = 3.0,
) -> tuple[str, str]:
    """
    يتصل بـ Gemini مع إعادة محاولة تلقائية والتحويل لنموذج بديل عند خطأ 503 أو الضغط المؤقت.
    يرجع: (نص التقرير, اسم النموذج الذي نجح فعلياً).
    """
    if models is None:
        models = [
            "gemini-2.5-flash",
            "gemini-2.5-flash-lite",
            "gemini-2.0-flash",
        ]

    client = genai.Client(api_key=api_key)
    retryable_markers = ("503", "UNAVAILABLE", "high demand", "429", "RESOURCE_EXHAUSTED", "overloaded")
    last_error = None

    for model_name in models:
        for attempt in range(1, max_retries_per_model + 1):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                )
                text = getattr(response, "text", None)
                if text and str(text).strip():
                    return str(text).strip(), model_name
                raise RuntimeError(f"استجابة فارغة من النموذج {model_name}")
            except Exception as e:
                last_error = e
                err_str = str(e)
                is_temporary = any(m.lower() in err_str.lower() for m in retryable_markers)

                if is_temporary and attempt < max_retries_per_model:
                    wait_sec = base_delay_sec * attempt
                    time.sleep(wait_sec)
                    continue

                # إذا انتهت محاولات النموذج الحالي أو كان الخطأ غير مؤقت، انتقل للنموذج البديل
                break

    raise RuntimeError(f"تعذر الاتصال بجميع نماذج Gemini البديلة. آخر خطأ: {last_error}")
