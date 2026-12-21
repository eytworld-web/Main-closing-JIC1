import wntr

# 1. تحميل ملف الشبكة (ضع اسم ملفك بصيغة .inp هنا)
inp_file = 'Net3.inp'
wn = wntr.network.WaterNetworkModel(inp_file)

# 2. إضافة سيناريو تسرب في إحدى العقد (Nodes) أو الأنابيب
# مثال: إضافة تسرب بمساحة 0.005 م² يبدأ في الساعة 10 ويستمر حتى الساعة 20
node = wn.get_node('123')  # استبدله برقم العقدة في شبكتك
node.add_leak(wn, area=0.005, start_time=10*3600, end_time=20*3600)

# 3. تشغيل المحاكاة الهيدروليكية
sim = wntr.sim.EpanetSimulator(wn)
results = sim.run_sim()

# 4. استخراج الضغط والتدفق عند العقدة المتأثرة
pressure = results.node['pressure']['123']
demand = results.node['demand']['123']

print("أقل ضغط مسجل خلال التسرب:", pressure.min())
print("متوسط الضغط:", pressure.mean())
