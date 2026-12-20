import hashlib,json,re,os
from pathlib import Path
import numpy as np
WORDS=frozenset("""
白色 黑色 红色 黄色 蓝色 橙色 绿色 灰色 粉色 紫色 棕色 米色 银色 金色 金黄 浅色 深色 褐色 黑白 高对比度 透明 半透明 深蓝色 浅蓝色 蓝绿色 亮绿色 渐变 几何体 抽象画 条纹 星星 图案 格子 圆点 斑点 纹理 格纹 轮廓 斑驳 光影 剪影 灯光
猫 短毛猫 长毛猫 橘猫 橘色 金渐层 橘白色 尾巴 四肢 伸展 仰卧 仰躺 侧卧 趴 端坐 镜头 抬头 爪印 水鸟 黑天鹅 海豚 雕塑 鸟 喜鹊 鹅 鱼 狗
鲜花 花瓶 花束 垂柳 柳树 树干 树林 树木 树叶 银杏树 树枝 树冠 灌木 行道树 草坪 池塘 湖面 水面 石块 岸边 桥 木桥 路灯 栅栏 地面 人行道 马路 街道 山峦 天空 蓝天 夕阳 夜间 黄昏 雪夜 雪地 雪天 积雪 白雪 薄雪 雪人 雪球 夜景 树荫 落叶 倒影 城市 高楼 高层 住宅楼 楼房 建筑 玻璃 幕墙 窗户
汽车 轿车 跑车 车头 车顶 自行车 电动车 车轮 路边 停放 正面 运动鞋 鞋带 标签 鞋底 鞋面 拖鞋 雨伞
桌面 木桌 桌上 桌下 椅子 红椅 帆布包 背包 纸箱 纸桶 托盘 地板 地毯 垫子 床铺 床单 窗帘 窗框 柜子 瓷砖 枕头 床底 电脑椅 塑料凳 蒸架 鸡蛋 木纹 盒 盖板 插线板 电线 锅面 炒锅 面条 筷子 白碗 米饭 餐盘 炸鸡 食物 西兰花 辣椒
笔记本电脑 电脑 显示器 音箱 鼠标 线缆 屏幕 平板 界面 图标 数字 标记 搜索 菜单 选项 条块 文字 圆形 并排 左侧 右侧 中央 左上角 右上角 桌旁 上方 下方 两台 两枚 三座 两个 室内 户外
""".split())
def tags(text):
 if not isinstance(text,str) or len(text)>1024:return []
 return sorted(w for w in WORDS if w in text)
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def load(p):return json.loads(p.read_text())
def build(base,root,q):
 manifest=load(base/'approved.json')
 docs=[];meta=[]
 for item in manifest:
  h=item['sha'];src=Path(item['src']);path=root/item['path']
  assert re.fullmatch(r'[0-9a-f]{64}',h) and path.parent==root/'journal/wechat/assets' and path.stem==h
  assert digest(path)==h and digest(src)==item['review']
  words=tags(load(src)['text'])
  if not words:continue
  meta.append([h,words]);docs.append(' '.join(words))
 vec=np.concatenate([q.encode(docs[i:i+5]) for i in range(0,len(docs),5)])
 temp=base/'scenes.tmp.npz'
 np.savez(temp,v=vec,info=json.dumps(meta,ensure_ascii=False),version=(q.MODELS/q.EMBED/'revision').read_text())
 temp.replace(base/'scenes.npz')
def rank(base,q,r,s):
 with np.load(base/'scenes.npz',allow_pickle=False) as f:
  if str(f['version'])!=(q.MODELS/q.EMBED/'revision').read_text():raise ValueError()
  meta=json.loads(str(f['info']));vec=f['v']
  if not all(re.fullmatch('[0-9a-f]{64}',h) and set(w)<=WORDS for h,w in meta):raise ValueError()
 v=q.encode(['Instruct: '+r.QUERY_TASK+'\nQuery: '+s])[0]
 scores=np.einsum('ij,j->i',vec,v,optimize=False)
 return [(meta[j][0],meta[j][1],float(scores[j])) for j in np.argsort(-scores,kind='stable')]
