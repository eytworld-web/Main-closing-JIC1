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
    if not api_key or not str(api_key).strip():
        raise ValueError("مفتاح Gemini API غير موجود. يرجى إدخاله في الإعدادات.")

    if models is None:
        models = [
            "gemini-3.8-flash",
            "gemini-3.5-flash-lite",
            "gemini-2.5-flash",
        ]

    client = genai.Client(api_key=api_key)
    retryable_markers = (
        "503", "unavailable", "high demand", "429",
        "resource_exhausted", "overloaded", "timeout",
    )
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
                err_str = str(e).lower()
                is_temporary = any(m in err_str for m in retryable_markers)

                if is_temporary and attempt < max_retries_per_model:
                    time.sleep(base_delay_sec * attempt)
                    continue

                # الانتقال للنموذج البديل عند انتهاء محاولات النموذج الحالي
                break

    raise RuntimeError(f"تعذر الاتصال بجميع نماذج Gemini البديلة. آخر خطأ: {last_error}")


def _df_preview(df, max_rows: int = 15) -> str:
    """تحويل مختصر وآمن لـ DataFrame إلى نص لإرساله للوكيل بدون تضخيم الـ Prompt."""
    if df is None or getattr(df, "empty", True):
        return "لا توجد بيانات."
    return df.head(max_rows).to_string(index=False)


def generate_nrw_diagnosis(results: dict, api_key: str, ili_info: dict | None = None, **kwargs) -> str:
    """
    الدالة الرئيسية التي يستدعيها app.py لتوليد التقرير التنفيذي لتشخيص الفاقد (NRW)
    لشبكة مدينة جدة الصناعية الأولى (JIC1) مع حماية تلقائية ضد خطأ 503.
    """
    wb = results.get("water_balance", {}) or {}
    ili = ili_info or {}

    amr_df = results.get("amr_alarms")
    removed_df = results.get("removed_office_meters")
    zeros_df = results.get("sudden_zeros")
    drops_df = results.get("consumption_drops")
    aging_df = results.get("aging_meters")
    dma_df = results.get("dma_summary")
    top_df = results.get("top_clients")
    unclass_df = results.get("unclassified_meters")
    warnings_list = results.get("warnings", [])

    prompt = f"""
أنت مهندس خبير في إدارة الفاقد المائي (NRW) وصيانة وتشغيل شبكات المياه الصناعية، وتعمل على تحليل تقرير الإغلاق الشهري لمدينة جدة الصناعية الأولى (JIC1).

اكتب تقريراً تنفيذياً احترافياً باللغة العربية (واضح، مباشر، ومناسب للإدارة العليا) بناءً على البيانات الفعلية التالية فقط دون اختراع أرقام:

1. **ميزان المياه:**
{wb}

2. **مؤشر الفاقد البنيوي (ILI / UARL):**
{ili if ili else "لم يتم حساب ILI."}

3. **ملخص توزيع المحطات (DMA):**
{_df_preview(dma_df, 10)}

4. **العدادات غير المصنّفة (تحتاج مراجعة عمود Zone):**
عددها: {0 if unclass_df is None or unclass_df.empty else len(unclass_df)}
{_df_preview(unclass_df, 10)}

5. **كبار العملاء (Top 10):**
{_df_preview(top_df, 10)}

6. **أكبر حالات الصفر المفاجئ:**
عددها الإجمالي: {0 if zeros_df is None or zeros_df.empty else len(zeros_df)}
{_df_preview(zeros_df, 10)}

7. **أكبر حالات الانخفاض الحاد في الاستهلاك:**
عددها الإجمالي: {0 if drops_df is None or drops_df.empty else len(drops_df)}
{_df_preview(drops_df, 10)}

8. **إنذارات AMR الفعلية في الموقع فقط (مصنفة وفق كتالوج DIEHL HYDRUS الرسمي C1, E4, E1, E7, A1, A3, A4, A5, A7, A9):**
عددها الإجمالي: {0 if amr_df is None or amr_df.empty else len(amr_df)}
{_df_preview(amr_df, 15)}

9. **العدادات المسحوبة / في المكتب / المستبدلة (معزولة عن إنذارات الموقع):**
عددها: {0 if removed_df is None or removed_df.empty else len(removed_df)}

10. **العدادات القديمة (عمرها 6 سنوات فأكثر - مع ملاحظة أن عمود Previous_Replacement_Reason يخص العداد القديم):**
عددها الإجمالي: {0 if aging_df is None or aging_df.empty else len(aging_df)}
{_df_preview(aging_df, 10)}

11. **تنبيهات جودة البيانات:**
{chr(10).join('- ' + str(w) for w in warnings_list[:15])}

المطلوب في التقرير:
- ملخص تنفيذي سريع يقيّم وضع الفاقد (NRW) ونطاقه.
- أهم 5 أسباب محتملة للفاقد الظاهري والحقيقي بناءً على الأرقام أعلاه.
- خطة عمل ميدانية مرتّبة بالأولوية (الأولوية القصوى: استبدال عدادات أكواد C1 و E4 في AMR وفق كتالوج DIEHL HYDRUS، ثم فحص الصفر المفاجئ والانخفاض الحاد، ثم معالجة A9/A7/E7/A1).
- توصيات واضحة لتحسين دقة البيانات وإغلاق الفجوة بين المحطات والعملاء.
"""

    report_text, used_model = call_gemini_with_fallback(
        api_key=api_key,
        prompt=prompt,
    )
    return f"> **النموذج المستخدم في التحليل:** `{used_model}`\n\n{report_text}"
