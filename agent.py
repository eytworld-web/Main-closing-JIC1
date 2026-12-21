import os
from google import genai


def generate_nrw_diagnosis(results, api_key=None):
  key = api_key or os.getenv("GEMINI_API_KEY")
  if not key:
    return (
        "⚠️ لم يتم إدخال مفتاح GEMINI_API_KEY. أضفه في الشريط الجانبي أو في"
        " إعدادات Secrets."
    )

  client = genai.Client(api_key=key)

  wb = results["water_balance"]
  current_loss = wb.get("Distribution / Unknown Loss (m³)", 0)
  total_pumped = wb.get("Total Pumped Water (m³)", 1)
  current_nrw = wb.get("NRW Percentage (%)", 0)
  current_cost = wb.get("Estimated Loss Cost (SAR)", 0)
  implied_rate = (
      (current_cost / current_loss)
      if current_loss > 0 and current_cost > 0
      else 4.50
  )

  # تجهيز القيم الشاذة
  outliers_txt = (
      results["outliers"].to_string(index=False)
      if results.get("outliers") is not None and not results["outliers"].empty
      else "لا توجد قيم شاذة متطرفة."
  )

  # تجهيز أكبر 10 عملاء
  top_clients_txt = (
      results["top_clients"].to_string(index=False)
      if results.get("top_clients") is not None
      and not results["top_clients"].empty
      else "غير متاح."
  )

  # تجهيز الصفر المفاجئ بعد استهلاك
  sz = results.get("sudden_zeros")
  if sz is not None and not sz.empty:
    sz_est_vol = sz["Prev_3M_Avg"].sum()
    sz_count = len(sz)
    sz_txt = (
        sz.head(15).to_string(index=False)
        + f"\n(إجمالي الحالات: {sz_count} عداد | إجمالي الاستهلاك الشهري المفقود"
        f" التقديري: {sz_est_vol:,.1f} م³)"
    )
  else:
    sz_est_vol = 0
    sz_count = 0
    sz_txt = "لا توجد حالات صفر مفاجئ بعد استهلاك."

  # تجهيز تناقص الاستهلاك (> 30%)
  cd = results.get("consumption_drops")
  if cd is not None and not cd.empty:
    cd_est_vol = cd["Missing_Volume_Est (m³)"].sum()
    cd_count = len(cd)
    cd_txt = (
        cd.head(15).to_string(index=False)
        + f"\n(إجمالي الحالات: {cd_count} عداد | إجمالي الكمية المتناقصة"
        f" التقديرية: {cd_est_vol:,.1f} م³)"
    )
  else:
    cd_est_vol = 0
    cd_count = 0
    cd_txt = "لا توجد حالات تناقص حاد > 30%."

  # حسابات أولية لاختبار التوصيات (What-If)
  total_recoverable_est = sz_est_vol + cd_est_vol
  new_loss_est = max(0, current_loss - total_recoverable_est)
  new_nrw_est = (new_loss_est / total_pumped * 100) if total_pumped > 0 else 0
  saving_sar_est = (current_loss - new_loss_est) * implied_rate

  prompt = f"""
أنت مهندس تشغيل وصيانة خبير في شبكات المياه الصناعية وتقليل فواقد المياه (NRW).
قم بتحليل بيانات الإغلاق الشهري التالية لمدينة جدة الصناعية الأولى (JIC1) واكتب **تقريراً تشخيصياً تنفيذياً مباشراً** باللغة العربية (بدون إنشائيات أو كلام عام).

### البيانات المستخرجة من ملف الإكسل:
1) **ميزان المياه الحالي:**
{wb}
(سعر المتر المكعب الضمني ≈ {implied_rate:.2f} ريال/م³)

2) **أخطاء البيانات والقيم الشاذة (Flowmeter Inflows):**
{outliers_txt}

3) **حالات الوقوف المفاجئ (صفر فجأة بعد استهلاك طبيعي - أعلى 15 حالة):**
{sz_txt}

4) **حالات تناقص الاستهلاك غير المبرر (> 30% عن متوسط آخر 3 شهور - أعلى 15 حالة):**
{cd_txt}

5) **أكبر 10 عملاء استهلاكاً:**
{top_clients_txt}

6) **أرقام اختبار التوصيات الأولية (What-If Simulation):**
- الفاقد الحالي: {current_loss:,.1f} م³ ({current_nrw:.2f}%)
- الكمية المحتمل استردادها إذا تم التحقق من جميع حالات الصفر المفاجئ ({sz_est_vol:,.1f} م³) وتناقص الاستهلاك ({cd_est_vol:,.1f} م³): إجمالي **{total_recoverable_est:,.1f} م³**
- الفاقد المتوقع بعد التصحيح (في حال كانت كلها أخطاء عدادات/فوترة): ≈ **{new_loss_est:,.1f} م³** (**{new_nrw_est:.2f}%**)
- الوفر المالي الشهري المتوقع: ≈ **{saving_sar_est:,.0f} ريال** (بناءً على سعر {implied_rate:.2f} ريال/م³)

---

### المطلوب في تقريرك بالضبط (التزم بهذه الأقسام الأربعة):

#### 1. التشخيص المباشر: أين المشكلة بالضبط؟
- سمِّ **الأرض/المصنع/العمود والتاريخ بالاسم والرقم** من البيانات أعلاه.
- وضّح أي الحالات **خطأ إدخال بيانات**، وأيها **عداد متوقف/صفر مفاجئ**، وأيها **تناقص حاد >30%**.

#### 2. خطة العمل الميدانية (الأسبوع القادم)
- أعطِ قائمة مرقمة ومحددة (من الأعلى أثراً مالياً وحجماً إلى الأقل) تتضمن: **اسم المصنع/القطعة (`Land No`) ← الإجراء المطلوب بالضبط** (مثل: فحص العداد والتأكد من عدم توقف التوربين/الحساس، قراءة فعلية بالموقع، معايرة عداد كبير، أو تصحيح سجل يوم معين).

#### 3. اختبار التوصيات والأثر المتوقع بعد التصحيح (Before vs After)
- اعرض **جدول مقارنة رقمي** يوضح:
  - الوضع الحالي (الفاقد م³، النسبة %، التكلفة ريال).
  - سيناريو **استرداد 50% من حالات العدادات المتوقفة/المتناقصة** (تحفظي/واقعي).
  - سيناريو **استرداد 100%** (متفائل).
- اذكر بوضوح: كم سيتبقى من الفاقد الفيزيائي الحقيقي (التسربات في الشبكة) إذا تم تصحيح هذه العدادات.

#### 4. التوصية النهائية
- سطران فقط تحسم فيهما: هل الأولوية الآن **لفريق العدادات والقراءات (فاقد تجاري)** أم **لفريق كشف التسربات تحت الأرض (فاقد فيزيائي)**؟ ولماذا؟
"""

  try:
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
    )
    return response.text
  except Exception as e:
    return f"حدث خطأ أثناء الاتصال بوكيل Gemini: {e}"
