#!/usr/bin/env python3
"""中文电商源抓取器：把没有可用 RSS 的中文站首页列表转成 RSS 2.0 文件。

只用 Python 标准库。只取公开列表页的标题 + 链接 + 发布时间，
不进详情页、不取正文、不取摘要、不登录、不绕反爬。
每个站之间至少停 2 秒。输出到 data/feeds/<id>.xml，
sources.json 里用 local:feeds/<id>.xml 引用（generate.py 支持 local: 前缀）。

某站本轮抓到少于 3 条时，不覆盖旧文件（该站首页偶尔返回不完整页面，
例如雨果网有时只返回 55KB 的空壳），保留上一轮的好文件。
例外：Google Trends（gtrends）是日榜快照，过滤后剩 0-2 条是正常情况，
0 条也写文件（表示今天没有产品类热搜）；只有拉取本身失败时才保留旧文件
（见 MIN_KEEP）。

2026-11-15 增 4 个产品热度信号源（用户批准）：Google Trends 美国热搜
（官方 RSS 拉取后否定词过滤）、NicheHunter TikTok Shop 日榜、
JadeShip 1688 七日榜（只取排名上升条目）、卖家精灵博客。
同日再增 Sell The Trend 爆款榜（用户批准）：月榜 Top 10 + 22 类目周榜
各取第 1 名，去重后通常 25 条（见 scrape_sellthetrend）。

用法：python3 tools/scrape_cn.py   （在站点根目录运行）
"""
import html
import json
import os
import re
import sys
import time
import urllib.error
import gzip
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FEED_DIR = os.path.join(ROOT, "data", "feeds")
UA = {"User-Agent": "ecommerce-hotBot/1.0 (+https://github.com/Staroltest/ecommerce-hot)"}
from datetime import timedelta
CST = timezone(timedelta(hours=8))


def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        # 2026-11-25 修：雨果网首页开始回 Content-Encoding: gzip（未请求也
        # 压），urllib 不自动解压，decode 后是乱码、正则 0 命中，cifnews
        # 连续 3 轮 0 条。按 gzip 魔数解压；非 gzip 体原样解码，不影响
        # 其他源。
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", errors="ignore")


def clean(text):
    """去标签、解实体后只取第一行非空文本并压缩空白。

    有些站的 <a> 里嵌套了摘要块（例如卖家之家），直接取全文会把摘要
    混进标题，必须只取第一行。
    """
    t = html.unescape(re.sub(r"<[^>]+>", "", text or ""))
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    first = lines[0] if lines else ""
    return re.sub(r"\s+", " ", first).strip()


# 2026-12-14：亿邦动力/电商报/卖家之家首页混入 31 条纯国内或通用科技
# 内容（豆包手机、美团自营厨房、贾跃亭造车、快手可灵 IPO 等），与跨境
# 选品无关且会进首页时间线；上一轮只清 store 后本轮抓取又全部回流，
# 故在抓取层加窄标题短语拦截（只拦下列具体短语，正常跨境新闻不受
# 影响；同名平台的跨境新闻若标题恰含这些短语会被拦，可经其余信源进入）。
DOMESTIC_OFFTOPIC = (
    "腾讯真有危机", "戴盟机器人", "爱上\u201c喝油\u201d", "豆包手机",
    "刚融完B+轮", "子午线完成", "AI办公吞噬企业软件",
    "得物\u201c生活服务\u201d", "华电电商", "特殊配方奶粉",
    "抖音扩充上门服务", "绝味控股廖记", "降低基金免税门槛",
    "电商周报：阿里字节", "一份国标为供应商能力", "美团下场做自营厨房",
    "贾跃亭不干了", "中国快递发展指数", "SAP ERP私有云",
    "B站AI创造公开赛", "三餐四季，生活百味", "飞猪租车自驾游",
    "「不如见一面」宠粉", "顺丰华东共享前置仓", "卖碎纸机，年入9亿",
    "千问办公\u201c应用\u201d上线", "可替你打电话", "快手可灵AI完成股改",
    "纳斯达克 100指数调整", "纳斯达克100指数调整",
    # 2026-12-16：12-15/16 多轮回流的纯国内内容（豆包/飞书 ARR、红果
    # 短剧收费、山姆平替、喜茶商超、宇树投资、京东脐橙、阿里妈妈艾菲
    # 奖、追觅俞浩、字节大模型 ARR、千问办公合作、董宇辉演唱会、刘强
    # 东发房、豆包 token、脉脉人才洞察、纳米 Work），只清 store/feed
    # 每轮抓取又回流，故加窄短语拦截；正常跨境新闻不受影响。
    "豆包工作日活1200万", "红果免费变免广告", "红果短剧", "山姆平替",
    "瓶子里的喜茶", "宇树科技突然", "奉节脐橙", "万相妙应", "追觅俞浩",
    "大模型业务ARR", "千问办公与轻松健康", "董宇辉开演唱会",
    "京东兄弟发房子", "豆包大模型日均", "脉脉发布2026年度人才洞察",
    "纳米Work发起百媒",
    # 2026-12-16 13:45：卖家之家转载重复（站内已有电商报版），清
    # store/feed 后抓取又回流，加整题窄拦截；原版已在 store 不受影响。
    "DeepSeek新版本发布：可实现代理购物",
    "亚马逊Amazon Now配送服务扩至美国18州",
    # 2026-12-16 14:15：本轮新进4条纯国内内容（美团AI浏览器、俞浩
    # 内部群喊话、淘宝天猫原创饰品、董宇辉直播带货），加窄短语拦截。
    "美团AI浏览器Tabbit", "曝俞浩内部群", "淘宝天猫加码原创饰品",
    "董宇辉找到新财路",
    # 2026-12-16 14:45：本轮新进2条纯国内内容（SmallRig公益影像
    # 创投会、字节Seedance 2.6发布），加窄短语拦截防回流。
    "斯莫格公益影像创投会", "字节跳动正式发布Seedance",
    # 2026-12-16 15:15：电商报纯国内内容（全国网约车订单），加窄拦截。
    "全国网约车订单",
    # 2026-12-16 15:45：电商报纯国内内容（苹果AI、京东冬保暖品类日、闲鱼服务代办），加窄拦截。
    "苹果AI终于来了", "京东冬保暖超级品类日", "闲鱼正式上线",
    # 2026-12-16 15:45 重抓新进2条火山引擎国内AI内容，加窄拦截。
    "火山引擎谭待", "火山引擎正在重写",
    # 2026-12-16 16:15：纯国内/无关内容（AI生产力与消费欲望泛论、
    # Apple智能京东换新促销），加窄拦截防回流。
    "AI生产力越强", "来京东捡漏换新",
    # 2026-12-16 16:15 重抓新进美团医药国内内容，加窄拦截。
    "美团医药健康会员卡",
    # 2026-12-16 18:15：纯国内/无关内容（韩妆回潮、消防车融资、
    # 张雪死对头破产、火山引擎汽车合作、许家印、京东健康、京东
    # 空调、微信功能），加窄拦截防回流。
    "韩妆回潮", "会飞的消防车", "张雪死对头", "火山引擎与东风奕派",
    "许家印老底", "京东健康即时零售", "京东空调成交额", "声音清晰度增强",
    # 2026-12-16 19:45：亿邦动力纯国内彩妆品牌内容，加窄拦截防回流。
    "毕生之研母公司入局彩妆",
    # 2026-12-16 21:15：电商报纯国内内容（美团王兴套现、三只羊注销、
    # 京东3C数码促销、字节元老离职），加窄拦截防回流。
    "美团王兴套现", "三只羊突然注销", "京东3C数码", "字节跳动痛失一位元老",
    # 2026-12-18 18:15：本轮新进纯国内/通用科技跑题，加窄短语拦截防回流。
    '四个月干到行业第一 豆包工作没有什么魔法',
    '狂奔的折叠屏 改不了手机厂商下跌的命',
    '温博士母公司将拓展品类：未来三年将入局个',
    '摩托罗拉拟推带摄像头耳机 Vision ',
    'AI开始替人行动 清华与蚂蚁联手攻关可信',
    '微信小店推出服饰激励政策：货架交易费率降',
    '珂谧营收约4.5亿元 线下复购率超50%',
    '华为云、Soul、元汐联合发布“一块情绪',
    '东方甄选布局即时零售 复制盒马还是山姆？',
    '航天科技电子超市平台 AI当“初审员”以',
    'HappyWan上线一周 阿里MaaS ',
    '梁文锋 来抢机器人的饭碗了',
    '航天科技电子超市平台办公类常采商品管理 ',
    '独家|“红美计划”升级：内测到餐、闪购与',
    '马斯克称Optimus需1万至2万台练手',
    'Cyera融资10亿美元 估值半年内升至',
    'OpenAI合并ChatGPT与Work',
    '4.3万AI代理对5300员工 一天互请',
    '抖音双12：大众羽绒服品牌领跑女装TOP',
    '市场监管总局批准美团收购麦芽田',
    '淘天集团知识产权治理：帮助商家挽回损失超',
    '京东低调上线出行类APP“云游咚咚”',
    '蚂蚁集团与清华大学共建可信人机协同联合研',
    '东方甄选首个自营饰品系列上线',
    '国家邮政局：1-11月快递业务量累计完成',
    '同程旅行：“跨年夜”搜索热度环比飙涨37',
    '京东物流“京宠达”首次开通高铁发运',
    '特斯拉二把手套现巨款走人',
    '罗永浩新直播电商公司“拾字路口”开启招聘',
    '新东方直播电商课程正式上线',
    '快手被重罚，摊上大事了',
    '快手摊上事了，被罚4个亿',
    '2026年知鹰奖揭晓，安踏、江南布衣、谷',
    '阿里妈妈受邀走进复旦管院，以万相点睛实战',
    '成交额同比增长105% 京东携手海信创造',
    'DeepSeek语音聊天功能上线',
    'Anthropic联合创始人放话：明年A',
    '新东方直播电商课程上线：俞敏洪带队，售价',
    '机器人产业利好不断，业绩高增长概念股出炉',
    '马斯克：Grok 1.7T 正进行强化学',
    # 2026-12-18 19:45：亿邦 Seedance 纠纷国内跑题连续三轮回流，加窄拦截。
    "巨日禄宣布远离Seedance",
    # 2026-12-18 20:15：电商报纯国内内容（抖音红人、娃哈哈薪资、
    # 华谊兄弟、小米YU7竞品），加窄拦截防回流。
    "红人电商下半场，抖音的含金量", "娃哈哈员工月薪8块钱",
    "华谊兄弟在崩溃的边缘", "小米YU7最大的对手来了",
    # 2026-12-24 03:45：雨果网京东/追觅国内融资跑题，加窄拦截防回流；
    # scrape_cifnews 此前未套用本表，本轮一并补上。
    "京东出手！追觅终于等来了",
    # 2026-12-24 10:45：亿邦/电商报国内跑题（抖音投放/AI短剧/优艾智合/
    # 月之暗面/字节股份/饮品/京东注资追觅/DeepSeek招聘/快递/宫百万/
    # 蔡磊/潘石屹），多条 09:15 清后回流，加窄拦截防再回流。
    "抖音“全域投放”升级至乘方", "AI短剧成品牌争夺年轻用户", "优艾智合预计12月30日", "月之暗面发布首款Flash模型", "盯上了字节的股份", "抖音生活服务：1-11月饮品", "京东拟向追觅科技注资", "传DeepSeek年薪1000万招聘", "快递行业创造历史，有人闷声发大财", "网红老虎宫百万", "京东原副总裁蔡磊", "千万网红宫百万人设崩塌", "突发，潘石屹摊上事了",
    # 2026-12-24 11:15：电商报京东年货节/海信国内跑题、卖家之家京东注资
    # 追觅回流、亚马逊数量折扣同事件重复条，加窄拦截防回流。
    "京东2027年货节将于1月14日", "海信发布“十年最强影游旗舰”",
    "曝京东拟20-30亿元注资追觅", "亚马逊数量折扣全面放开：FBA减免门槛升至5%",
    # 2026-12-24 12:45：12:15 清后回流的跑题/重复5条（亿邦AI榜/佳简
    # 几何/Adobe同事件重复、电商报腾讯QClaw、卖家之家OpenAI CEO泛AI），
    # 加窄拦截防再回流；Adobe保留版标题不同，不受影响。
    "94.35分登顶全球AI榜", "佳简几何魏民",
    "Adobe数据：网络星期一销售156亿美元", "腾讯QClaw今日起正式停运",
    "OpenAI CEO：AI模型已在某些方面超越人类",
    # 2026-12-24 13:45：亿邦上海AI词元补贴为国内泛AI政策，与跨境
    # 选品无关，加窄拦截防回流。
    "上海AI词元补贴每月最高5000元",
    # 2026-12-24 16:15：电商报国内跑题15条、卖家之家P-4同事件重复与
    # 腾讯QClaw停运回流，加窄拦截防回流。
    "黄金消费线上化提速", "顺丰同城多举措", "小红书正式打通", "双12账单看完", "第十四场京东品酒会", "这6个“不均衡”", "抖音大批吃播网红", "小米汽车哈尔滨新店", "抖音在上海大量买地", "女装界泡泡玛特", "梁文锋太猛了", "刘强东父母在食堂煮饺子", "广东夫妇造出爆款首饰", "小鹏汽车二把手", "小米7.79亿港元入股", "亚马逊集中下发P-4审核", "腾讯QClaw今日起正式停止运营",
    # 2026-12-24 16:15 重抓亿邦恢复新进国内跑题3条，加窄拦截。
    "拼多多想让老人少走", "复盘2026中国零售", "智能座舱下一场竞赛",
    # 2026-12-24 19:15：电商报国内跑题8条（京东美的/奢品节促销/拼多多
    # 老年人服务/网红宫百万/腾讯优图/蔡磊妻子/抖音生活服务/苏宁易采云），
    # 加窄拦截防回流。
    "刘强东拿下美的空调", "京东奢品节", "老年人来电优先转人工",
    "宫百万跑路回国", "腾讯撤销优图实验室", "蔡磊妻子自曝",
    "抖音生活服务：“跨年”搜索量", "苏宁易采云",
    # 2026-12-24 20:15：电商报国内跑题4条（蔡磊病情x2/淘宝仿款下架/
    # 刘强东救追觅），加窄拦截防回流。
    "刘强东兄弟蔡磊", "一款衣服被抄", "刘强东救追觅",
    "刘强东好兄弟蔡磊",
    # 2026-12-24 21:45：亿邦闲鱼手艺人/天猫黄金老字号为国内电商
    # 内容，与跨境选品无关，加窄拦截防回流。
    "闲鱼如何用", "天猫与老字号们如何把黄金",
    # 2026-12-25 11:45：电商报/卖家之家国内跑题多条前两轮清后回流，
    # 加窄拦截防再回流（追觅/京东厨具促销/年终奖/快手展会/韵达无人机/
    # 美团旅行/抖音方便菜/曹操出行/吴永辉/马斯克英伟达/OpenAI 3D/
    # 马斯克算力与大模型/美股）。
    "追觅暴涨700%", "苏泊尔、哈尔斯、康巴赫", "京东公布2026年终奖", "快手电商：2027年计划开展55场", "韵达舟山海岛物流无人机", "美团旅行元旦预测", "抖音电商：年终狂欢季期间方便菜", "曹操出行取得天津市", "追觅拿下巨额贷款", "原字节Seed一号位吴永辉", "马斯克拿下英伟达", "用代码搭建3D世界", "1640 亿美元建 4 大算力基地", "马斯克突然调整大模型迭代路线", "美股三大指数集体收涨",
    # 2026-12-25 12:15：亿邦京东AI办公/建筑智能体/AI代码、电商报
    # 八卦/抖音文旅为国内或跑题内容，加窄拦截防回流。
    "京东上线AI办公电商版", "Trunk Tools:建筑工程智能体",
    "四成开发者上线过自己看不懂的AI代码", "黄乐老公给所有男人上了一课",
    "抖音生活服务：过去一年文旅",
    # 2026-12-25 12:45：卖家之家 ChatGPT 全球应用下载榜为泛 AI
    # 内容，与跨境选品无关，加窄拦截防回流。
    "ChatGPT登顶2026全球应用下载榜",
    # 2026-12-25 13:15：亿邦百度搭子央国企大标为国内泛 AI 内容，
    # 与跨境选品无关，加窄拦截防回流。
    "百度搭子没把Agent当工具卖",
    # 2026-12-25 15:45：电商报嘀嗒出行/俞敏洪/豆包之父/微信微短剧、
    # 亿邦天猫年货节/Claude Code/Anthropic工程师为国内或泛AI跑题，
    # 加窄拦截防回流。
    "嘀嗒出行：12月31日", "俞敏洪卸任东方甄选", "豆包之父或将离职",
    "微短剧\\u0026小说", "接档双旦礼遇季",
    "Claude Code作者95%工作搬上云端 代码审查", "Anthropic工程师数月未写代码",
    # 2026-12-25 16:15：电商报苏宁/宇树/淘宝天猫年货节为国内
    # 电商或国内产业内容，与跨境选品无关，加窄拦截防回流。
    "苏宁易购与苏粮集团", "宇树王兴兴的对手", "淘宝天猫开启2027年年货节",
    "雷鸟创新完成股改",
    # 2026-12-25 16:45：电商报同程艺龙酒店科技为国内酒旅内容，
    # 与跨境选品无关，加窄拦截防回流。
    "同程艺龙酒店科技签约门店",
    # 2026-12-25 17:15：电商报京东AI办公电商版为国内电商工具
    # 内容，与跨境选品无关，加窄拦截防回流。
    "京东AI办公电商版",
    # 2026-12-25 17:45：亿邦拉夏贝尔线下、电商报范冰冰/京东体检/字节人才/直播超级主播/吴永辉为国内内容，加窄拦截防回流。
    "拉夏贝尔探索AI经营", "范冰冰做出电商大爆款",
    # 2026-12-25 19:15：电商报雷军直播为国内内容，加窄拦截防回流。
    "雷军直播被玩坏了", "京东体检中关村院区", "字节跳动痛失核心人才", "直播电商正在走出超级主播时代", "字节吴永辉或将离职",
    # 2026-12-25 19:45：电商报娃哈哈改名/网易有道人事为国内内容，加窄拦截防回流。
    "娃哈哈突然改名", "网易有道丁磊卸任董事长",
    # 2026-12-25 19:45 二抓：电商报李嘉诚/小杨哥/比亚迪/京东图书/娃哈哈工厂为国内内容，加窄拦截防回流。
    "李嘉诚突发消息", "小杨哥彻底觉醒", "比亚迪要搞F1车队", "比亚迪抄袭案惊天反转", "京东图书星光书市", "娃哈哈大批工厂停工",
    # 2026-12-26 14:15：电商报佛山床垫/追觅爆单/范冰冰爆款/娃哈哈复工为国内内容，加窄拦截防回流。
    "佛山老板造出爆款床垫", "追觅突然爆单", "范冰冰杀疯了", "娃哈哈下沙基地",
    # 2026-12-26 19:45：亿邦电商周报（天猫/京东年货节、抖音千川）为国内内容，加窄拦截防回流。
    "天猫/京东年货节定档",
)


def is_domestic_offtopic(t):
    return any(w in t for w in DOMESTIC_OFFTOPIC)


def rfc822(dt):
    return format_datetime(dt.astimezone(CST))


def write_rss(path, title, link, items):
    """items: list of (title, link, datetime|None)."""
    rss = ET.Element("rss", {"version": "2.0"})
    ch = ET.SubElement(rss, "channel")
    ET.SubElement(ch, "title").text = title
    ET.SubElement(ch, "link").text = link
    ET.SubElement(ch, "description").text = title + "（首页抓取，仅标题与链接）"
    for t, l, pub in items:
        it = ET.SubElement(ch, "item")
        ET.SubElement(it, "title").text = t
        ET.SubElement(it, "link").text = l
        if pub:
            ET.SubElement(it, "pubDate").text = rfc822(pub)
    ET.ElementTree(rss).write(path, encoding="utf-8", xml_declaration=True)


def scrape_ebrun_fixed():
    h = fetch("https://www.ebrun.com/")
    out, seen = [], set()
    for m in re.finditer(
        r'<a[^>]+href="(https://www\.ebrun\.com/(\d{4})(\d{2})(\d{2})/\d+\.shtml)"[^>]*>(.*?)</a>',
        h, re.S):
        link, y, mo, d, raw = m.groups()
        t = clean(raw)
        if is_domestic_offtopic(t):  # 2026-12-14 国内跑题窄拦截，见 DOMESTIC_OFFTOPIC
            continue
        if len(t) >= 6 and link not in seen:
            seen.add(link)
            out.append((t, link, datetime(int(y), int(mo), int(d), 12, tzinfo=CST)))
    return out


def scrape_cifnews():
    h = fetch("https://www.cifnews.com/")
    out, seen = [], set()
    for m in re.finditer(r'<a[^>]*href="(https://www\.cifnews\.com/article/\d+)"[^>]*data-fetch-title="([^"]+)"', h):
        link, t = m.groups()
        t = clean(t)
        # 2026-12-11：标题含“APP用户专享”的是雨果网自家 APP 推广（如
        #   “APP用户专享！视频课程礼包免费领！”），纯促销信息，本站不收，
        #   且该文常驻首页会反复入库。规则只拦此窄模式，正常跨境新闻不受影响。
        if "APP用户专享" in t:
            continue
        if is_domestic_offtopic(t):
            continue
        if len(t) >= 6 and link not in seen:
            seen.add(link)
            out.append((t, link, None))
    if len(out) < 3:  # 备用：标题与链接顺序相反的写法
        for m in re.finditer(r'<a[^>]*data-fetch-title="([^"]+)"[^>]*href="(https://www\.cifnews\.com/article/\d+)"', h):
            t, link = m.groups()
            t = clean(t)
            if "APP用户专享" in t:  # 2026-12-11：雨果网自家 APP 推广，纯促销，不收
                continue
            if is_domestic_offtopic(t):
                continue
            if len(t) >= 6 and link not in seen:
                seen.add(link)
                out.append((t, link, None))
    return out


def scrape_dsb():
    h = fetch("https://www.dsb.cn/")
    out, seen = [], set()
    for m in re.finditer(r'"title":"([^"]{6,80})","slug":"([a-z0-9]+)"', h):
        t, slug = m.groups()
        link = "https://www.dsb.cn/p/" + slug
        if link in seen:
            continue
        seen.add(link)
        # 2026-11-17：国内医药合作签约（如“九州通医药集团与三元基因签署
        #   战略合作协议”）是纯国内商业新闻，与跨境选品无关，且会进入首页
        #   时间线（时间线按时间取前 100 条，不按分数），此前 12:23 轮次已
        #   下架过同类条目。规则：标题同时含“医药”和“签署/战略合作”才拦，
        #   只含“医药”的跨境医药类目/合规新闻不受影响。代价：跨境医药合作
        #   签约类新闻若只经电商报进来也会被拦，可经其余信源进入。
        t_clean = clean(t)
        if is_domestic_offtopic(t_clean):  # 2026-12-14 国内跑题窄拦截
            continue
        if "医药" in t_clean and ("签署" in t_clean or "战略合作" in t_clean):
            continue
        # 2026-12-03：奖学金公布、公益助残、无障碍出行、Robotaxi 是纯国内
        #   非电商新闻，与跨境选品无关，且会进入首页时间线（时间线按时间取
        #   前 100 条，不按分数）。此前 16:15 轮次已下架同类 4 条。
        #   规则只拦这四类窄模式：含“奖学金”拦；“公益”须同时含助力/残障/
        #   捐赠/帮扶才拦（跨境电商公益培训、助农公益不受影响）；含
        #   “Robotaxi”/“听障”拦。代价：跨境公益助农类新闻若只经电商报
        #   进来且标题同时命中会被拦，可经其余信源进入。
        if "奖学金" in t_clean:
            continue
        if "公益" in t_clean and any(w in t_clean for w in ("助力", "残障", "捐赠", "帮扶")):
            continue
        if "Robotaxi" in t_clean or "听障" in t_clean:
            continue
        # 2026-12-03：标题含“发生性关系”/“出轨”的是名人性丑闻八卦（本轮
        #   电商报“黄仁勋承认跟黄乐多次发生性关系”，2026-11-25 还有同类
        #   “黄仁勋摊牌了，自爆不止出轨两次”），与跨境选品无关且涉诽谤风险，
        #   绝不能上站；“淘宝闪购”是纯国内即时零售业务（本轮“淘宝闪购再建
        #   3万个骑士友好社区”），属国内电商内容，本站不收。规则均为窄标题
        #   匹配，正常跨境新闻不受影响。代价：“出轨”在物流语境可指列车脱轨，
        #   极小概率误拦中欧班列事故新闻，可经其余信源进入。
        if "发生性关系" in t_clean or "出轨" in t_clean or "淘宝闪购" in t_clean:
            continue
        # 2026-12-07：标题同时含“抽”和“卡”的是消费抽奖卡券促销（本轮
        #   京东图书“抽百元图书卡读年度好书”），纯国内促销，与跨境选品
        #   无关，且会进入首页时间线。规则只拦“抽卡”组合，正常跨境新闻
        #   不受影响。代价：含“抽卡”的跨境抽奖/盲盒类新闻若只经电商报
        #   进来会被拦，可经其余信源进入。
        if "抽" in t_clean and "卡" in t_clean:
            continue
        # 2026-12-11：本轮电商报 4 条纯国内内容进入首页时间线（时间线按
        #   时间取前 100 条，不按分数）。规则只拦这四类窄模式，正常跨境
        #   新闻不受影响。代价：同名国内平台/频道的跨境新闻若只经电商报
        #   进来会被拦，可经其余信源进入。
        #   “超品日”是京东国内大促事件（如“京东家电家居全渠道超品日
        #   助力松下释放增长潜力”），纯国内促销 PR；“得物”是国内潮流
        #   电商 App 的产品动态；“京东超市”是京东国内超市频道动态；
        #   “高德”是国内地图/智慧城市新闻（如横琴智慧岛）。
        if "超品日" in t_clean or "得物" in t_clean or "京东超市" in t_clean or "高德" in t_clean:
            continue
        # 在该条目附近找 published_at
        window = h[max(0, m.start() - 600):m.end() + 1200]
        dm = re.search(r'"published_at":"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})"', window)
        pub = None
        if dm:
            try:
                pub = datetime.strptime(dm.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=CST)
            except ValueError:
                pub = None
        out.append((clean(t), link, pub))
    return out


def scrape_mjzj():
    h = fetch("https://www.mjzj.com/")
    out, seen = [], set()
    for m in re.finditer(r'<a[^>]+href="(https?://mjzj\.com/article/[a-z0-9]+|//mjzj\.com/article/[a-z0-9]+)"[^>]*>(.*?)</a>', h, re.S):
        link, raw = m.groups()
        link = "https:" + link if link.startswith("//") else link
        t = clean(raw)
        if is_domestic_offtopic(t):  # 2026-12-14 国内跑题窄拦截，见 DOMESTIC_OFFTOPIC
            continue
        if len(t) >= 6 and link not in seen:
            seen.add(link)
            out.append((t, link, None))
    return out


# ---------------------------------------------------------------- 产品热度信号源
# 2026-11-15 接入（用户批准）。只取公开列表页的标题 + 链接 + 时间，
# 不进详情页、不取正文、不取销量以外的任何字段、不登录。

def scrape_nichehunter():
    """NicheHunter TikTok Shop 每日 Top 10。

    页面是 Next.js 服务端渲染，10 条商品在 JSON-LD ItemList 里
    （含商品名、商品页链接、销量/预估收入/评分等描述），直接解析 JSON，
    不依赖 JS。标题取商品名，链接取商品页，时间取榜单日期
    （ItemList 名称里的 YYYY-MM-DD，中午 12:00 CST）。
    销量数字只在写中文简介时用，不进 RSS（RSS 只放标题 + 链接 + 时间）。
    """
    h = fetch("https://nichehunter.com/tools/winning-product-finder/")
    out, seen = [], set()
    pub = None
    for m in re.finditer(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', h, re.S):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        if not isinstance(data, dict) or data.get("@type") != "ItemList":
            continue
        dm = re.search(r"(\d{4})-(\d{2})-(\d{2})", data.get("name", ""))
        if dm:
            try:
                pub = datetime(int(dm.group(1)), int(dm.group(2)), int(dm.group(3)),
                               12, tzinfo=CST)
            except ValueError:
                pub = None
        for el in data.get("itemListElement", []) or []:
            it = el.get("item", {}) if isinstance(el, dict) else {}
            t = clean(it.get("name", ""))
            link = (it.get("url", "") or "").strip()
            if len(t) >= 6 and link and link not in seen:
                seen.add(link)
                out.append((t, link, pub))
        break
    return out[:10]


def scrape_jadeship():
    """JadeShip 1688 七日榜（按 7 日销量排的 Top 50）。

    取数逻辑：本页只有 amount_sold 一种排序，没有单独的“涨幅榜”，
    因此取其中较上一周期排名上升的条目（卡片里 lucide-arrow-up 标记，
    数字为上升位数），按原排名顺序取前 10 条（2026-11-15 用户定：先上线过渡，避免单源刷屏；根本修法是生成器单源上限）。下降（arrow-down）与
    无升降标记的新上榜条目不取。标题取商品名，链接取商品页
    （去掉 ?agent= 推广参数），时间取 Last bought 的 GMT 时间戳。
    """
    h = fetch("https://www.jadeship.com/feed/top/7-days/1688")
    out, seen = [], set()
    for m in re.finditer(r'id="item-1688-(\d+)"', h):
        seg = h[m.start():m.start() + 4000]
        tm = re.search(r'<h3[^>]*title="([^"]+)"', seg)
        if not tm:
            continue
        t = clean(tm.group(1))
        am = re.search(r'lucide-arrow-(up|down)[^>]*>.*?</svg>\s*(\d+)', seg, re.S)
        if not am or am.group(1) != "up":
            continue
        lm = re.search(r'title="([A-Z][a-z]{2}, \d{2} [A-Z][a-z]{2} \d{4} \d{2}:\d{2}:\d{2}) GMT"',
                       seg)
        pub = None
        if lm:
            try:
                pub = datetime.strptime(lm.group(1), "%a, %d %b %Y %H:%M:%S") \
                    .replace(tzinfo=timezone.utc).astimezone(CST)
            except ValueError:
                pub = None
        link = "https://www.jadeship.com/item/1688/" + m.group(1)
        if len(t) >= 6 and link not in seen:
            seen.add(link)
            out.append((t, link, pub))
        if len(out) >= 10:
            break
    return out


def scrape_sellersprite():
    """卖家精灵博客列表页。标题与日期都在列表页内。

    注意：裸域名 sellersprite.com 在当前环境 DNS 解析失败，
    必须用 www 子域名。标题取文章标题（已是中文），链接取文章页，
    时间取文章信息区的 YYYY-MM-DD（中午 12:00 CST）。
    """
    h = fetch("https://www.sellersprite.com/cn/blog/")
    out, seen = [], set()
    for m in re.finditer(
            r'<div class="article-title">\s*<a href="(/cn/blog/[^"]+)">([^<]+)</a>', h):
        path, t = m.groups()
        t = clean(t)
        dm = re.search(r"(\d{4})-(\d{2})-(\d{2})", h[m.end():m.end() + 500])
        pub = None
        if dm:
            try:
                pub = datetime(int(dm.group(1)), int(dm.group(2)), int(dm.group(3)),
                               12, tzinfo=CST)
            except ValueError:
                pub = None
        link = "https://www.sellersprite.com" + path
        if len(t) >= 6 and link not in seen:
            seen.add(link)
            out.append((t, link, pub))
    return out


# ---------------------------------------------------------------- Sell The Trend 爆款榜
# 2026-11-15 接入（用户批准）。月榜 Top 10 + 22 个类目周榜各取第 1 名，
# 去重后通常 25 条左右（同一产品常跨多个类目登顶，如 SafeHoot 同时是
# 环保/时尚/健康三个类目的第 1 名，2026-11-15 实测 22 类目只有 15 个
# 不同产品）。只取公开列表页的标题 + 链接 + 时间，不进详情页、不取正文、
# 不登录。周榜只取第 1 名是防刷屏上限（之前 JadeShip 一度占热点 19/20，
# 用户已批过按源截流的做法；根本修法仍是生成器单源上限）。
# 每条产品的数字信息（月榜 Stats 行、周榜类目平均利润率/竞争程度）
# 不进 RSS，只写 sidecar data/feeds/sellthetrend-meta.json，
# 供写中文简介时用；RSS 仍只放标题 + 链接 + 时间。

# 22 个类目 slug（见 https://www.sellthetrend.com/basic-sitemap.xml
# 里的 /niche/<slug>，不含 categories 索引页）。
STT_NICHES = [
    "automotive-accessories", "baby-and-parenting-essentials",
    "beauty-and-personal-care", "cooking-and-kitchen-gadgets",
    "eco-friendly-essentials", "electronics-and-tech-gadgets",
    "fashion-and-apparel", "fitness-and-exercise",
    "garden-and-patio-essentials", "health-wellness-and-recovery",
    "hobby-and-creative-kits", "home-improvement-and-decor",
    "jewelry-and-watches", "office-and-productivity",
    "outdoor-and-survival-gear", "personalized-and-custom-gifts",
    "pet-products", "phone-accessories", "seasonal", "sports",
    "tools-and-diy-hardware", "travel-and-digital-nomad-gear",
]
STT_MONTHS = {n: i + 1 for i, n in enumerate(
    ["January", "February", "March", "April", "May", "June", "July",
     "August", "September", "October", "November", "December"])}
# 每条产品的数字信息（写中文简介用），按链接做键。
STT_META = {}


def _stt_text(snippet):
    """去标签、解实体后压缩成一行全文（与 clean() 只取第一行不同，
    周榜的日期/利润率/竞争程度在同一段落的不同行里）。"""
    t = html.unescape(re.sub(r"<[^>]+>", " ", snippet or ""))
    return re.sub(r"\s+", " ", t).strip()


def _stt_strip_marks(t):
    """去掉标题里的 ™ / ® / © 与 emoji（周榜标题常带，如 CapKeeper™ 🧢✨）。"""
    t = re.sub(r"[™®©]", "", t)
    t = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]+", "", t)
    return re.sub(r"\s+", " ", t).strip(" -–—")


def scrape_sellthetrend():
    """Sell The Trend 月榜 + 类目周榜。

    月榜：主榜页 Monthly Winning Products Archive 标题（h2）之前的
    前 10 条带编号产品 h3（形如 <h3><b>1. <a href="…pid=…">…</a></b></h3>），
    链接取 pid 链接；日期取标题里的 "(Updated for November 2026)"，
    定为当月 1 日 12:00 CST。产品下方的 Stats 行记入 sidecar。
    周榜：每个类目页取 "Top N … (Products) to Dropship This Week" 里的
    第 1 名（h3 形如 <h3>1. <a href="…pid=…">…</a></h3>），链接取 pid 链接；
    日期取页内 "Weekly Intelligence Summary" 里的 "for November 15th, 2026"
    （取不到时用 JSON-LD dateModified 的日期），定为当日 12:00 CST；
    类目平均利润率与竞争程度也记入 sidecar。类目页之间停 1 秒。
    单个类目页拉取失败时跳过该类目，不影响其余类目。
    """
    out, seen = [], set()
    now = datetime.now(CST)
    pat = re.compile(
        r'<h3[^>]*>(?:\s*<b>)?\s*(\d+)\.\s*<a\s+href="([^"]*pid=[^"]*)"[^>]*>(.*?)</a>',
        re.S)
    # --- 月榜 ---
    h = fetch("https://www.sellthetrend.com/blog/winning-products")
    pub_m = None
    month_label = ""
    dm = re.search(
        r"Updated for (January|February|March|April|May|June|July|August|"
        r"September|October|November|December) (\d{4})", h)
    if dm:
        month_label = dm.group(0)
        try:
            pub_m = datetime(int(dm.group(2)), STT_MONTHS[dm.group(1)], 1, 12,
                             tzinfo=CST)
        except ValueError:
            pub_m = None
    if pub_m is not None and pub_m > now:
        # 月榜常提前翻到下月（如 11 月底已标 "Updated for December 2026"），
        # 未来日期会虚增新鲜度并长期置顶，钳制到抓取日（2026-11-28 补）。
        pub_m = now
    cut = len(h)
    for m in re.finditer(r"<h2[^>]*>(.*?)</h2>", h, re.S):
        if "Monthly Winning Products Archive" in clean(m.group(1)):
            cut = m.start()
            break
    n_month = 0
    for m in pat.finditer(h[:cut]):
        rank, link, raw = m.groups()
        if int(rank) < 1 or int(rank) > 10:
            continue
        t = _stt_strip_marks(clean(raw))
        link = html.unescape(link)
        if len(t) < 3 or link in seen:
            continue
        seg = h[m.end():m.end() + 3000]
        sm = re.search(r"Stats:</i></b><i><span[^>]*>(.*?)</span>", seg, re.S)
        stats = clean(sm.group(1)) if sm else ""
        seen.add(link)
        out.append((t, link, pub_m))
        STT_META[link] = {"kind": "monthly", "rank": int(rank),
                          "stats": stats, "month": month_label}
        n_month += 1
        if n_month >= 10:
            break
    # --- 周榜：22 类目各取第 1 名 ---
    for slug in STT_NICHES:
        time.sleep(1)
        p = None
        for attempt in range(2):
            try:
                p = fetch("https://www.sellthetrend.com/niche/" + slug)
                break
            except Exception as e:
                # 类目页偶尔拉取失败（连拉 23 个页时易被限流），隔 3 秒重试一次；
                # 再失败就跳过该类目，不影响其余类目（下轮再试）。
                if attempt == 0:
                    time.sleep(3)
                else:
                    print(f"sellthetrend: {slug} fetch failed ({e}), skipped",
                          flush=True)
        if p is None:
            continue
        niche = slug.replace("-", " ").title()
        hm = re.search(r"<h1[^>]*>(.*?)</h1>", p, re.S)
        if hm:
            nm = re.match(r"Best Trending (.+?) (?:Products )?to Dropship",
                          clean(hm.group(1)))
            if nm:
                niche = nm.group(1)
        pub_w, margin, competition = None, "", ""
        si = p.find("Weekly Intelligence Summary")
        if si >= 0:
            stext = _stt_text(p[si:si + 3000])
            dw = re.search(
                r"for\s+([A-Z][a-z]+)\s+(\d{1,2})(?:st|nd|rd|th),\s*(\d{4})",
                stext)
            if dw:
                try:
                    pub_w = datetime(int(dw.group(3)), STT_MONTHS[dw.group(1)],
                                     int(dw.group(2)), 12, tzinfo=CST)
                except ValueError:
                    pub_w = None
            mm = re.search(r"average profit margin of\s+([\d.]+%)", stext)
            if mm:
                margin = mm.group(1)
            cm = re.search(r"and\s+(low|medium|high)\s+competition", stext)
            if cm:
                competition = cm.group(1)
        if pub_w is None:
            jm = re.search(r'"dateModified"\s*:\s*"(\d{4})-(\d{2})-(\d{2})', p)
            if jm:
                pub_w = datetime(int(jm.group(1)), int(jm.group(2)),
                                 int(jm.group(3)), 12, tzinfo=CST)
        if pub_w is not None and pub_w > now:
            pub_w = now
        # 第 1 名：锚定在周榜标题之后（标题有两种写法：
        #   "Top 10 Fitness & Exercise Products to Dropship This Week"
        #   或 "Top 10 Automotive Accessories to Dropship This Week"，
        #   有的带 Products 有的不带，不要锚定 Products）。
        anchor = p.find("to Dropship This Week")
        wm = pat.search(p[anchor:anchor + 20000]) if anchor >= 0 else None
        if not wm or int(wm.group(1)) != 1:
            print(f"sellthetrend: {slug} no #1 product found, skipped",
                  flush=True)
            continue
        link = html.unescape(wm.group(2))
        t = _stt_strip_marks(clean(wm.group(3)))
        if len(t) < 3:
            continue
        if link in seen:
            # 同一产品常在多个类目同时登顶（如 SafeHoot 同时是环保/时尚/
            # 健康三个类目的第 1 名）：feed 里只留一条，但把类目都记进
            # sidecar，写简介时可写“多类目第 1 名”。
            prev = STT_META.get(link)
            if prev and prev.get("kind") == "weekly" \
                    and niche not in prev.get("niches", []):
                prev.setdefault("niches", []).append(niche)
            continue
        seen.add(link)
        out.append((t, link, pub_w))
        STT_META[link] = {"kind": "weekly", "rank": 1, "niche": niche,
                          "niches": [niche],
                          "margin": margin, "competition": competition}
    with open(os.path.join(FEED_DIR, "sellthetrend-meta.json"),
              "w", encoding="utf-8") as f:
        json.dump(STT_META, f, ensure_ascii=False, indent=1)
    return out


# ---------------------------------------------------------------- TokConnect / 蝉妈妈
# 2026-11-18 接入（用户批准“先加最强的两个”）。
# TokConnect：美国 TikTok Shop 数据站，三页同一表格结构，无登录墙。
#   注意：产品行里没有单品链接（只有产品名 + 数字），因此条目链接用榜单页
#   + ?product=<slug>-<rank>（generate.py 的 norm_link 只去 fragment 与
#   utm_*，其余参数保留，去重不塌；链接本身打开就是该产品所在的榜单页）。
#   日期取页面 updated_time（榜单更新日，定为当日 12:00 CST），不用抓取日冒充。
#   上限（防刷屏；用户已批过按源截流的做法，根本修法仍是生成器单源上限）：
#   Rising 只取前 10，Breakout 全取 18 条，搜索榜只取主榜前 10。
#   产品数字（销售额/涨幅/件数/搜索量）不进 RSS，只写 sidecar
#   data/feeds/tokconnect-meta.json，供写中文简介时用（与 STT 同例）。
# 蝉妈妈：运营圈抖音销量周榜文章。发现用 sitemap-yyq.xml（1MB，
#   20 小时内复用本地缓存，不每半小时全量拉）；标题取文章页 <title>
#   （去掉 " - 蝉妈妈运营圈" 后缀；只取标题，不取正文——文章页在这里就是
#   条目本身，与卖家精灵博客同理，用户已点头）；时间取 sitemap lastmod；
#   只收标题含“榜”的文章（销量榜/小店榜/品牌榜/带货视频榜等）；标题另存 chanmama-titles.json 缓存，
#   已取过的标题不再重复拉——不缓存会让每轮把 7 天内上百篇文章重拉一遍。

TOK_META = {}


def _tok_slug(name):
    """产品名 -> URL 安全的 slug（ASCII 字母数字，其余变 -）。"""
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return slug or "product"


def _tok_updated(h):
    """页面 updated_time meta -> 当日 12:00 CST；取不到抛错（走旧文件保护）。"""
    m = re.search(r'updated_time"\s+content="(\d{4})-(\d{2})-(\d{2})', h)
    if not m:
        raise RuntimeError("tokconnect: no updated_time meta")
    return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12,
                    tzinfo=CST)


def _tok_cells(row):
    """一行 <tr> -> (rank, name, sub, {data-label: 文本}, cells)。
    榜单行：rank 在 <td class="rank">，产品名在 <td class="pk"> 的 <strong>，
    数字列带 data-label 属性。"""
    cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
    if len(cells) < 2:
        return None
    rank_m = re.search(r"(\d+)", clean(cells[0]))
    rank = int(rank_m.group(1)) if rank_m else 0
    nm = re.search(r"<strong>([^<]+)</strong>", cells[1])
    name = _stt_strip_marks(clean(nm.group(1))) if nm else clean(cells[1])
    sm = re.search(r'<span class="sub">([^<]+)</span>', cells[1])
    sub = clean(sm.group(1)) if sm else ""
    labs = {}
    for lm in re.finditer(r'<td[^>]*data-label="([^"]+)"[^>]*>(.*?)</td>', row, re.S):
        labs[lm.group(1)] = clean(lm.group(2))
    return rank, name, sub, labs, cells


def _tok_write_meta():
    with open(os.path.join(FEED_DIR, "tokconnect-meta.json"),
              "w", encoding="utf-8") as f:
        json.dump(TOK_META, f, ensure_ascii=False, indent=1)


def scrape_tokconnect_rising():
    """TokConnect Rising：本周涨最快 50 条，只取前 10。"""
    h = fetch("https://tokconnect.com/trends/tiktok-shop/rising-products/")
    pub = _tok_updated(h)
    out, seen = [], set()
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", h, re.S):
        if "<td" not in row:
            continue
        parsed = _tok_cells(row)
        if not parsed:
            continue
        rank, name, sub, labs, _cells = parsed
        if not rank or len(name) < 3:
            continue
        link = ("https://tokconnect.com/trends/tiktok-shop/rising-products/"
                "?product=" + _tok_slug(name) + "-" + str(rank))
        if link in seen:
            continue
        seen.add(link)
        out.append((name, link, pub))
        TOK_META[link] = {"kind": "rising", "rank": rank,
                          "price": labs.get("Price", ""),
                          "revenue7d": labs.get("Revenue, 7 days", ""),
                          "growth": labs.get("Growth, added revenue", ""),
                          "units7d": labs.get("Units, 7 days", ""),
                          "creators": labs.get("Creators", ""),
                          "commission": labs.get("Commission", ""),
                          "category": sub}
        if len(out) >= 10:
            break
    _tok_write_meta()
    return out


def scrape_tokconnect_breakout():
    """TokConnect Breakout：新品爆发榜 18 条，全取。"""
    h = fetch("https://tokconnect.com/trends/tiktok-shop/breakout-products/")
    pub = _tok_updated(h)
    out, seen = [], set()
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", h, re.S):
        if "<td" not in row:
            continue
        parsed = _tok_cells(row)
        if not parsed:
            continue
        rank, name, sub, labs, _cells = parsed
        if not rank or len(name) < 3:
            continue
        link = ("https://tokconnect.com/trends/tiktok-shop/breakout-products/"
                "?product=" + _tok_slug(name) + "-" + str(rank))
        if link in seen:
            continue
        seen.add(link)
        out.append((name, link, pub))
        TOK_META[link] = {"kind": "breakout", "rank": rank,
                          "price": labs.get("Price", ""),
                          "units30d": labs.get("Units, 30 days", ""),
                          "reviews": labs.get("Reviews", ""),
                          "reviews_per_1000": labs.get("Reviews per 1,000 units", ""),
                          "creators": labs.get("Creators", ""),
                          "commission": labs.get("Commission", ""),
                          "category": sub}
    _tok_write_meta()
    return out


def scrape_tokconnect_search():
    """TokConnect 搜索榜：取主榜（"Product topics people are searching
    on TikTok this week"，11 条）前 10；"Fastest risers" 与 "TikTok names
    itself" 两表暂不取（同一批词会重复，且后者无涨幅）。"""
    h = fetch("https://tokconnect.com/trends/products/")
    pub = _tok_updated(h)
    out, seen = [], set()
    tables = re.findall(r"<table[^>]*>(.*?)</table>", h, re.S)
    main = None
    for tb in tables:
        ths = [re.sub(r"<[^>]+>", "", x).strip()
               for x in re.findall(r"<th[^>]*>(.*?)</th>", tb, re.S)]
        if ths == ["#", "Search topic", "7-day searches", "7-day trend",
                   "Videos"]:
            main = tb
            break
    if main is None:
        raise RuntimeError("tokconnect-search: main table not found")
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", main, re.S):
        if "<td" not in row:
            continue
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(cells) < 5:
            continue
        rank_m = re.search(r"(\d+)", clean(cells[0]))
        rank = int(rank_m.group(1)) if rank_m else 0
        topic = _stt_strip_marks(clean(cells[1]))
        if not rank or len(topic) < 3:
            continue
        link = ("https://tokconnect.com/trends/products/"
                "?topic=" + _tok_slug(topic) + "-" + str(rank))
        if link in seen:
            continue
        seen.add(link)
        out.append((topic, link, pub))
        TOK_META[link] = {"kind": "search", "rank": rank,
                          "searches7d": clean(cells[2]),
                          "trend": clean(cells[3]),
                          "videos": clean(cells[4])}
        if len(out) >= 10:
            break
    _tok_write_meta()
    return out


CHANMAMA_SITEMAP = "https://www.chanmama.com/open/sitemap-yyq.xml"
CHANMAMA_SITEMAP_CACHE = os.path.join(FEED_DIR, "chanmama-sitemap.xml")
CHANMAMA_TITLES_CACHE = os.path.join(FEED_DIR, "chanmama-titles.json")
CHANMAMA_CACHE_SECONDS = 20 * 3600


def scrape_chanmama():
    """蝉妈妈运营圈抖音销量周榜文章。

    发现用 sitemap-yyq.xml（1MB，20 小时内复用本地缓存，不每半小时
    全量拉）；标题取文章页 <title>（去掉 " - 蝉妈妈运营圈" 后缀；
    只取标题，不取正文——文章页在这里就是条目本身，与卖家精灵博客
    同理，用户已点头）；时间取 sitemap lastmod；只收标题含“榜”的文章
    （栏目名常换：销量榜/小店榜/品牌榜/带货视频榜，单字“榜”兜底；
    2026-11-28 前只收“销量榜/周榜”，栏目改名后连续 10 天 0 条）。
    标题另存 chanmama-titles.json 缓存（{链接：[标题，
    lastmod]}，超 8 天的清理），已取过的标题不再重复拉——不缓存会
    导致每轮把 7 天内上百篇文章重拉一遍。
    """
    xml = None
    if os.path.exists(CHANMAMA_SITEMAP_CACHE):
        age = time.time() - os.path.getmtime(CHANMAMA_SITEMAP_CACHE)
        if age < CHANMAMA_CACHE_SECONDS:
            with open(CHANMAMA_SITEMAP_CACHE, encoding="utf-8") as f:
                xml = f.read()
    if xml is None:
        xml = fetch(CHANMAMA_SITEMAP)
        with open(CHANMAMA_SITEMAP_CACHE, "w", encoding="utf-8") as f:
            f.write(xml)
    now = datetime.now(CST)
    arts = []
    for m in re.finditer(r"<loc>([^<]+)</loc>\s*<lastmod>([^<]+)</lastmod>", xml):
        loc, lm = m.groups()
        if "/yunyingquan/article/" not in loc:
            continue
        try:
            pub = datetime.fromisoformat(lm).astimezone(CST)
        except ValueError:
            continue
        if (now - pub).days > 7:
            continue
        arts.append((loc, pub))
    titles = {}
    if os.path.exists(CHANMAMA_TITLES_CACHE):
        try:
            titles = json.load(open(CHANMAMA_TITLES_CACHE, encoding="utf-8"))
        except (json.JSONDecodeError, AttributeError):
            titles = {}
    # 清掉超 8 天的缓存标题（按缓存时记的 lastmod）
    fresh = {}
    for l, v in titles.items():
        try:
            if isinstance(v, list) and len(v) == 2 \
                    and (now - datetime.fromisoformat(v[1])).days <= 8:
                fresh[l] = v
        except (ValueError, TypeError):
            continue
    titles = fresh
    out = []
    dirty = False
    for link, pub in sorted(arts, key=lambda x: x[1], reverse=True):
        ent = titles.get(link)
        t = ent[0] if ent else None
        if t is None:
            try:
                h = fetch(link)
            except Exception as e:
                print(f"chanmama: {link} fetch failed ({e}), skipped", flush=True)
                continue
            tm = re.search(r"<title>([^<]+)</title>", h)
            if not tm:
                continue
            t = re.sub(r"\s*-\s*蝉妈妈运营圈\s*$", "", clean(tm.group(1)))
            titles[link] = [t, pub.isoformat()]
            dirty = True
            time.sleep(1)
        if len(t) < 6:
            continue
        if "榜" not in t:
            continue
        out.append((t, link, pub))
    if dirty:
        with open(CHANMAMA_TITLES_CACHE, "w", encoding="utf-8") as f:
            json.dump(titles, f, ensure_ascii=False, indent=1)
    return out


# Google Trends 泛热搜否定词：体育、娱乐、政治类标记词（词边界匹配）。
# 榜单是英文热搜词，人名本身无法枚举，所以同时看标题、首条新闻标题、
# 新闻来源三处；命中即丢弃。注意：故意没放 game / series / season /
# coach / trial / player 这些词——它们常出现在真实商品趋势里
# （游戏机、产品系列、季节性商品、Coach 品牌、free trial、
# 播放器），放进来会误杀产品信号。残留的人名类热搜（如纯人名，无任何
# 体育/娱乐标记词）曾靠打分沉底，但 2026-11-15 证实该假设不成立；
# 现由 GTRENDS_GATE_RE 商业词门槛兜底。
# 美式球队昵称、trade、stadium、troops 也在列：球队人名类热搜常以
# 交易流言（"XXX trade-or-keep"）或球队名形式出现，只靠联赛词拦不住。
GTRENDS_DENY = re.compile(
    r"\b(?:nfl|nba|wnba|mlb|nhl|ncaa|fifa|uefa|mls|pga|lpga|atp|wta|ufc|wwe|aew|espn"
    # --- 2026-11-24 补：第 40 次漏网（未遂，重抓时发现：本轮 "lexie hull"，
    #   首条新闻是 Observer "The Essentials With Lexie Hull: Throne of
    #   Glass, Cabo and Makeup Put to the WNBA Test"，WNBA 球员的明星生活方式
    #   专栏，新闻标题里的 "Makeup" 既救回了人名规则、又通过了 gate（makeup
    #   在 gate 词表里）。人名热搜不是选品信号。只加联赛词 "wnba"——旧规则
    #   的 \bnba\b 匹配不到 WNBA（词界问题）；gate 里的 makeup 保留，真实美妆
    #   爆款热搜不受影响。---
    r"|football|basketball|baseball|hockey|soccer|tennis|golf|boxing|wrestling"
    r"|quarterback|qbs?|tds?|touchdown|mvp|playoffs?|super\s+bowl|world\s+cup|champions\s+league"
    r"|premier\s+league|la\s+liga|serie\s+a|europa\s+league|all-star|all\s+star"
    r"|draft|injury|trade|stadium|arena|troops|military"
    r"|nuggets|sixers?|lakers|celtics|yankees|dodgers|cowboys|patriots|chiefs|eagles"
    r"|warriors|knicks|bulls|heat|bucks|suns|mavericks|raiders|broncos|packers"
    r"|steelers|ravens|bengals|browns|texans|colts|jaguars|titans|vikings|lions"
    r"|bears|falcons|saints|buccaneers|panthers|cardinals|rams|seahawks|49ers"
    r"|chargers|jets|giants|dolphins|bills"
    r"|movie|films?|tv\s+show|episode|album|concert|tour|grammy|oscar|emmy"
    r"|golden\s+globe|actor|actress|singer|rapper|celebrity|snl|saturday\s+night\s+live"
    r"|netflix|disney|marvel|starz|paramount|hulu|peacock|hbo|showtime|trailer|president|white\s+house|senate|congress|election"
    r"|minister|prime\s+minister|lobbyist|summit|protest|war|sports?|athlete"
    r"|nfl\.com|nhl\.com|nbcsports|yahoo\s+sports|fox\s+sports|cbs\s+sports"
    r"|the\s+athletic|bleacher\s+report|sporting\s+news|sports\s+illustrated|sky\s+sports"
    r"|variety|deadline|hollywood\s+reporter|tmz|billboard|rolling\s+stone|imdb"
    r"|pitchfork|nme|stereogum|consequence"
    # --- 2026-11-15 补：音乐节名（14:15 轮次 "camp flog gnaw 2026 lineup"
    #   漏网冲进热点第 3：4 词标题不触发人名规则，新闻源 Pitchfork、
    #   新闻标题含 Amazon Music 亦无否定词命中）---
    r"|flog\s+gnaw|coachella|lollapalooza|bonnaroo|stagecoach|rolling\s+loud|governors\s+ball"
    r"|politico|the\s+hill"
    # --- 2026-11-15 补：体育/天气/事故/娱乐/政治类通用词（之前只列了
    # 联赛与球队名，拦不住 game/vs/风暴/枪击这类热搜）---
    r"|game|games|match|matches|score|scores|scoring|vs|versus|win|wins|won|winning|loss|losses|beat|beats|beaten|championship|champions|tournament|tournaments|league|leagues|semifinal|quarterfinal|fixture|fixtures|race|racing|fight|fights|bout|knockout|upset|shutout|touchdown|homer|home\s+run|penalty|penalties|referee"
    r"|storm|storms|hurricane|hurricanes|tornado|tornadoes|earthquake|earthquakes|flood|floods|flooding|waves|tsunami|eruption|eruptions|blizzard|wildfire|wildfires|rain|rains|snow|snowfall|heatwave|heat\s+wave|cold\s+snap|drought|tormenta|lluvia|terremoto|huracán|inundación|sequía|sismo|nevada|volcano|volcanic|avalanche|landslide|typhoon|cyclone|monsoon"
    r"|shooting|shootings|crash|crashes|collision|death|deaths|died|dies|killed|killing|murder|murders|arrested|arrest|arrests|police|explosive|explosives|lawsuit|lawsuits|sued|explosion|blast|attack|attacks|attacked|hostage|missing|funeral|obituary|passed\s+away|stabbing|robbery|burglary|hijack|kidnap"
    # --- 2026-11-24 补：第 39 次漏网（本轮 "union nj fire"，首条新闻是 CBS
    #   "Union, New Jersey fire burns through row of stores"，新泽西州联合市
    #   商铺火灾新闻，新闻标题里的 "row of stores"（stores）既救回了人名规则
    #   （3 词标题 "union nj fire" 命中 GTRENDS_NAME_RE）、又通过了 gate，
    #   进了首页时间线。火灾事故新闻不是选品信号。只加火灾动词短语
    #   "fire burns/rips/tears/destroys/guts/engulfs/breaks out/damages"——
    #   裸词 fire 不加，Amazon Fire / Fire TV 等真实产品热搜不受影响；gate
    #   里的 store/stores 保留，真实零售店热搜不受影响。---
    r"|fire\s+(?:burns?|rips?|tears?|destroys?|guts?|engulfs?|breaks?\s+out|damages?|sparks?|erupts?|claims?|kills?|injures?)"
    # --- 2026-11-15 补：西语事故/娱乐词（12:15 轮次两条漏网均为西语标题：
    #   "la mansion vip" 是西语真人秀，"aeropuerto internacional de miami"
    #   是西语空难新闻，事故/娱乐词只有英文版拦不住）---
    r"|aeropuerto|colisi[oó]n|choque|accidente|avi[oó]n|heridos?|muertos?|fallecid[oa]s?|tiroteo|incendio|explosi[oó]n|desaparecid[oa]s?|secuestro"
    r"|mansi[oó]n|espect[aá]culos|telenovela|famoso|famosa|cantante|actriz|pel[ií]cula|estreno|concurso|gran hermano"
    r"|premiere|premieres|finale|finales|cast|director|producers?|novel|memoir|documentary|podcast|podcasts|chart|charts|song|songs|lyrics|hollywood"
    r"|vote|votes|voter|voters|ballot|ballots|poll|polls|polling|vice\s+president|senator|senators|congressman|congresswoman|governor|governors|mayor|mayors|parliament|cabinet|democrat|democrats|republican|republicans|liberal|liberals|conservative|conservatives|campaign|campaigns|rally|rallies|debate|debates|impeachment|court|judge|judges|supreme\s+court|verdict|indictment|subpoena|sanction|sanctions"
    # --- 2026-11-15 补：游戏名与航天新闻（14:45 轮次两条漏网冲进热点第 3、4：
    #   "when does gta 6 online come out"（Forbes，含 release 被商业词救回）、
    #   "spacex starship rocket launch"（CNN，含 launch 被商业词救回）。
    #   只加具体游戏名与航天专名，不加 xbox/playstation/nintendo——
    #   主机类热搜可能是真实选品信号（配件需求），靠打分沉底而非硬拦。---
    # --- 2026-11-16 补：金融类股票抛售（第 7 次漏网："greg abel berkshire
    #   hathaway stock sales"（Yahoo Finance），靠 gate 里的 sales 一词放行。
    #   只加 "stock sale(s)" 短语：裸词 stock 不能加，"in stock" 是产品信号；
    #   gate 里的 sales 保留，"holiday sales" 类购物热搜仍可通过。---
    # --- 2026-11-18 补：流媒体订阅类热搜（第 10 次漏网：本轮 "starz"，首条新闻
    #   是 Mashable 的 Paramount+ 黑五流媒体订阅折扣，新闻标题里的 black friday
    #   既救回了单字标题规则、又通过了 gate，冲进热点第 3。流媒体订阅折扣不是
    #   选品信号。只加品牌名（starz/paramount/hulu/peacock/hbo/showtime，与已
    #   有的 netflix/disney 同类）；裸词 streaming 不加——直播电商新闻里也会出
    #   现 streaming（如 TikTok live streaming sales），加了会误杀真实选品信号。
    #   代价：未列入的流媒体品牌（如 Crunchyroll）仍可能漏网，届时再补。---
    # --- 2026-11-18 补：名人穿搭导购类热搜（第 11 次漏网：本轮 "cox"，首条新闻
    #   是 People 的 Courteney Cox 穿搭文，标题尾 "Shop Similar Pieces" 里的
    #   shop 既救回了单字标题规则、又通过了 gate，冲进首页时间线。名人穿搭
    #   导购不是选品信号。只加 "shop similar / shop the look / shop the style"
    #   这类导购固定短语；裸词 shop 保留，真实购物热搜不受影响。---
    r"|shop\s+similar|shop\s+the\s+look|shop\s+the\s+style"
    r"|gta|grand\s+theft\s+auto|fortnite|minecraft|roblox|call\s+of\s+duty|zelda|elden\s+ring|genshin|honkai|overwatch|valorant|apex\s+legends|league\s+of\s+legends|world\s+of\s+warcraft|baldur'?s\s+gate"
    # --- 2026-11-18 补：应用商店类热搜（第 12 次漏网：本轮 "play store"，首条新闻
    #   是 Mercari 安卓应用从 Google Play Store 下架，标题/新闻里的 "store"
    #   一词通过了 gate。应用商店本身不是可售商品，相关热搜不是选品信号。
    #   只加 "play store / google play / app store" 三个短语；裸词 store 保留，
    #   真实零售店热搜不受影响。---
    r"|play\s+store|google\s+play|app\s+store"
    # --- 2026-11-18 补：召回类热搜（第 13 次漏网：本轮 "product recall"，首条新闻
    #   是 Fox Business 的降压药全国召回（疑似金属污染），标题里的 "product"
    #   一词通过了 gate，冲进热点第 11 位。召回是安全新闻，不是商品走红，
    #   更不是需求激增的选品信号。只加 recall/recalls/recalled；gate 里的
    #   product 保留，真实产品热搜不受影响。---
    r"|recall|recalls|recalled"
    # --- 2026-11-18 补：健康/环保榜单类热搜（第 14 次漏网：本轮 "toxic hall
    #   of shame"，首条新闻是 CNN 的年度有毒化学品 "Hall of Shame" 榜单，
    #   新闻标题里的 "Black Friday"（榜单赶在黑五前发布）通过了 gate，
    #   冲进热点第 11 位。健康环保榜单是倡导新闻，不是商品走红，更不是
    #   需求激增的选品信号。只加 "hall of shame" 固定短语；gate 里的
    #   black friday 保留，真实黑五购物热搜不受影响。---
    r"|hall\s+of\s+shame"
    # --- 2026-11-20 补：美妆颁奖榜单变体（第 19 次漏网：本轮 "jennifer
    #   lawrence"，首条新闻是 IMDb 的 "Jennifer Lawrence Rocks the Wet Hair
    #   Trend for Wwd's Beauty Inc Awards"，新闻标题里的 beauty 既救回了
    #   人名规则、又通过了 gate；"Beauty Inc Awards" 不含 "beauty awards"
    #   短语，旧规则拦不住。两处修：(1) "beauty award(s)" 扩展为
    #   "beauty (inc )award(s)"，覆盖 WWD Beauty Inc Awards；(2) 娱乐
    #   资讯源加 imdb——IMDb 是纯娱乐站，首条新闻出自 IMDb 的热搜基本是
    #   名人新闻，不是选品信号。gate 里的 beauty 保留，真实美妆爆款热搜
    #   不受影响。---
    r"|beauty\s+(?:inc\s+)?awards?"
    # --- 2026-11-19 补：宝可梦卡牌资讯站名类热搜（第 16 次漏网：本轮 "pokebeach"，
    #   首条新闻是 PokeBeach 的 "Gold & Silver TCG Products to Release Alongside
    #   Pokemon ex…"，新闻标题里的 "products" 既救回了单字标题规则、又通过了 gate，
    #   冲进热点第 2 位。热搜词本身是宝可梦卡牌资讯站名，不是商品名；资讯站名
    #   热搜不是选品信号。只加站名 "pokebeach"；gate 里的 products 保留，
    #   真实产品热搜不受影响。---
    r"|pokebeach"
    # --- 2026-11-19 补：房地产类热搜（第 17 次漏网：本轮 "housing"，首条新闻
    #   是 CNBC 的 "Two new housing reports point to bleak winter ahead, with
    #   record low sales"，新闻标题里的 "sales"（指房屋销量）既救回了单字标题
    #   规则、又通过了 gate，冲进首页时间线。房地产新闻不是选品信号。只加
    #   "housing"；gate 里的 sales 保留，真实购物热搜不受影响。---
    r"|housing"
    # --- 2026-11-19 补：外汇汇率类热搜（第 18 次漏网：本轮 "dolar hoje"，
    #   巴西雷亚尔兑美元汇率查询，首条新闻 UOL "Dólar fecha a R$ 5,87,
    #   maior valor em 19 meses; Ibovespa cai mais de 1%" 里的 "R$ 5,87"
    #   被 gate 的 $+数字规则当成价格信号放行。只加汇率市场专名
    #   （dolar/dólar/ibovespa/cotação）；裸词 euro 不加——另在 $ 规则上
    #   加前置字母否定（见 GTRENDS_GATE_RE / GTRENDS_COMMERCE_RE），
    #   让 R$/US$/A$ 这类货币符号报价不再算价格信号。---
    r"|dolar|dólar|ibovespa|cotaç[aã]o|cotacao|euro\s+hoje"
    # --- 2026-11-20 补：第 20、21 次漏网（本轮两条同进首页时间线）：
    #   \"regions\"——Reuters 首条新闻 \"More Russian regions limit fuel
    #   sales as Ukrainian drone strikes hit refinery\"，新闻标题里的
    #   \"sales\"（燃油限售）既救回了单字标题规则、又通过了 gate；通用名词
    #   regions 本身不是商品信号，与第 17 次漏网 \"housing\"（房屋销量新闻
    #   里的 sales）同一模式，只加 \"regions\"。
    #   \"warren buffett\"——CNBC 首条新闻 \"Warren Buffett donates $5.5
    #   billion…\"，捐款金额里的 \"$5.5\" 被 $+数字规则当成价格信号，既救回
    #   了人名规则、又通过了 gate。两处修：(1) 加人名 \"warren buffett\"
    #   （巴菲特/伯克希尔/捐款新闻，不是选品信号）；(2) 加捐款类词
    #   donat(e/es/ed/ing/ion/ions)——捐款新闻里的金额不是商品价格，今后
    #   \"X donates $Y\" 类热搜直接拦住。gate 里的 $+数字与 sales 保留，
    #   真实价格/销量热搜不受影响。---
    r"|regions|warren\s+buffett|donat(?:e|es|ed|ing|ion|ions)"
    # --- 2026-11-20 补：第 22 次漏网（本轮 "elise stefanik"，首条新闻是
    #   华盛顿邮报 "Stefanik family's DC home sells to mystery buyer for
    #   $900K over list price"，房屋售价里的 "$900K" 被 $+数字规则当成商品
    #   价格信号，既救回了人名规则、又通过了 gate，冲进热点第 3 位。政客
    #   人名热搜不是选品信号。只加姓氏 "stefanik"；gate 里的 $+数字保留，
    #   真实价格热搜不受影响。---
    r"|stefanik"
    # --- 2026-11-21 补：第 23、24 次漏网（本轮 "soxx"、"btc price"，同进
    #   热点第 6、7 位，均由 2026-11-21 00:48 轮次入库、05:45 轮次发现）：
    #   "soxx"——Benzinga "1000 Invested iShares PHLX SOX Semiconductor
    #   Sector Index Fund 15 Years Ago…"，投资回顾文，新闻标题里的 "$1,000"
    #   被 $+数字规则当成价格信号，既救回了单字标题规则、又通过了 gate；
    #   "btc price"——Motley Fool "Crypto Market Today: Bitcoin Approaches
    #   $60,000 as ETF Outflows Surpass $2.5 Billion"，新闻标题里的 "$60,000"
    #   同样被 $+数字规则放行。半导体 ETF 回顾与比特币行情都是金融新闻，
    #   不是选品信号。只加专名 soxx / bitcoin / btc 与通用词 etf（ETF
    #   本身是金融产品，不会是可售商品信号）；gate 里的 $+数字保留，真实
    #   价格热搜不受影响。---
    r"|soxx|bitcoin|btc|etf"
    # --- 2026-11-21 补：第 25 次漏网（本轮 "colin farrell"，首条新闻是
    #   PR Newswire "…Help Raise Over $3 Million For EB Research Partnership
    #   At New York Gala"，慈善晚会筹款新闻，标题里的 "$3 Million" 被 $+数字
    #   规则当成价格信号，既救回了人名规则、又通过了 gate，冲进热点第 5 位。
    #   与第 20、21 次漏网（warren buffett 捐款 $5.5 billion）同一模式，
    #   只是动词是 raise 不是 donate，donat 拦不住。只加人名 "colin farrell"
    #   与筹款类词 gala / fundrais… / "raise(s/d) (over) $数字"（晚会筹款、
    #   众筹募资新闻里的金额不是商品价格；"raises prices by $5" 这类中间隔
    #   了词的不命中）；gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|colin\s+farrell|gala|fundrais(?:e|es|ed|ing|er|ers)?|rais(?:e|es|ed|ing)\s+(?:over\s+)?\$"
    # --- 2026-11-21 补：第 26 次漏网（本轮 "kevin durant"，首条新闻是
    #   WSJ "Exclusive | Kevin Durant Lists U-Shaped Arizona House for $13.9
    #   Million"，豪宅挂牌价里的 "$13.9" 被 $+数字规则当成商品价格信号，
    #   既救回了人名规则、又通过了 gate，冲进热点第 5 位。与第 22 次漏网
    #   "elise stefanik"（政客住宅以高于挂牌价 $900K 售出）同一模式：名人
    #   豪宅挂牌/售出新闻不是选品信号。只加人名 "kevin durant"；gate 里的
    #   $+数字保留，真实价格热搜不受影响。---
    r"|kevin\s+durant"
    # --- 2026-11-21 补：第 27 次漏网（本轮 "ken griffin"，首条新闻是
    #   Pittsburgh Post-Gazette "Carnegie museum receives $5M gift and 3
    #   rare dinosaurs from Ken Griffin"，捐赠金额 "$5M" 被 $+数字规则当成
    #   商品价格信号，既救回了人名规则（新闻标题里的 gift 也在救援词表
    #   里）又通过了 gate，冲进热点第 3 位。与第 20、21 次 "warren buffett"
    #   （捐款 $5.5 billion）与第 25 次 "colin farrell"（筹款 $3 Million）
    #   同一模式：名人捐赠新闻里的金额不是商品价格。只加人名
    #   "ken griffin"；gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|ken\s+griffin"
    # --- 2026-11-21 补：第 28 次漏网（本轮 5 条黑五 deals 查询同进热点 20：
    #   "best tech black friday deals" 第 3、"apple black friday deals 2026"
    #   第 5、"nintendo switch 2 black friday deals" 第 7、"black friday sale
    #   deals" 第 10、"biggest black friday deals" 第 15，另有 11-15 入库的
    #   同题旧条。均为无具体商品的通用导购榜单查询（Wirecutter/CNN/NBC 等
    #   deals 汇总），靠 gate 里的 black friday 一词放行；黑五季 Trends 日榜
    #   本来就以这类查询为主。只加 "black friday (sale )deals" 固定模式：
    #   品牌/零售商专指查询（apple black friday、lego black friday、
    #   target/home depot black friday 2026）不含 deals，不受影响；裸词
    #   black friday 仍可通过 gate，购物季信号保留。---
    r"|black\s+friday(?:\s+\w+)?\s+deals"
    # --- 2026-11-21 补：第 29 次漏网（本轮 "costco thanksgiving holiday
    #   store closures"，首条新闻是 TheStreet "Costco Makes a Tough Store
    #   Closure Decision"，靠 gate 里的 costco 与 store 两词放行，冲进热点
    #   第 2 位。零售商节假日闭店/关店是门店运营新闻，没有商品、没有折扣、
    #   没有需求信号，不是选品信号。只加 "store closure(s)" 固定短语；
    #   gate 里的 costco 与裸词 store 保留，真实零售购物热搜不受影响。---
    r"|store\s+closures?"
    # --- 2026-11-22 补：第 30、31 次漏网（本轮 "unemployment"、"nordvpn"
    #   同进热点第 10、11 位，均由 2026-11-22 17:35 轮次入库）：
    #   "unemployment"——KTLA 首条新闻 "Southern California duo stole
    #   $2.1 million in unemployment benefits"，失业救济金诈骗案涉案金额
    #   "$2.1" 被 $+数字规则当成价格信号，既救回了单字标题规则、又通过了
    #   gate。只加 "unemployment"；gate 里的 $+数字保留，真实价格热搜不
    #   受影响。
    #   "nordvpn"——Gizmodo 首条新闻 "NordVPN at $2.99 a Month Costs Less
    #   Than Your Airport Coffee This Thanksgiving"，黑五 VPN 订阅折扣文，
    #   "$2.99" 同样被 $+数字规则放行。VPN 是数字订阅服务，不是跨境实物
    #   商品，订阅折扣不是选品信号。加裸词 vpn 与四大品牌名
    #   nordvpn/expressvpn/surfshark/protonvpn；gate 里的 $+数字保留。
    #   代价：极小众的 "vpn router" 这类硬件热搜也会被拦，接受这点损失。---
    r"|unemployment|vpn|nordvpn|expressvpn|surfshark|protonvpn"
    # --- 2026-11-23 补：第 32 次漏网（本轮 "cnbc make it"，首条新闻是 CNBC
    #   Make It "Google worker earns $323,000 a year but he lives on minimum
    #   wage"，薪资/个人理财故事，新闻标题里的 "$323,000" 被 $+数字规则当成
    #   价格信号放行，冲进热点第 9 位。同 #30（"$2.1 million" 失业救济金
    #   诈骗案）、#31（"$2.99 a month" VPN 折扣）一样是 $+数字误放。
    #   只加薪资故事固定模式 "earns $X a year" 与 "minimum wage"；
    #   gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|earns?\s+\$?[\d,]+\s+a\s+year|minimum\s+wage"
    # --- 2026-11-23 补：第 33 次漏网（本轮 "bill hader"，首条新闻是 Digg
    #   "The Cat in the Hat's latest trick is a reported $70 million
    #   worldwide"，电影票房新闻，票房金额 "$70 million" 被 $+数字规则当成
    #   商品价格信号，既救回了人名规则、又通过了 gate，冲进热点第 8 位。
    #   同 #20/21（warren buffett 捐款 $5.5 billion）、#22（stefanik 豪宅
    #   $900K）、#25（colin farrell 筹款 $3 Million）一样是新闻标题里的
    #   $ 金额误放。只加人名 "bill hader"；gate 里的 $+数字保留，真实价格
    #   热搜不受影响。---
    r"|bill\s+hader"
    # --- 2026-11-23 补：第 34 次漏网（本轮 "copper price"，首条新闻是
    #   Bloomberg "Copper Wavers Near $12,000 a Ton After Meltdown on AI
    #   Jitters"，大宗商品铜价新闻，标题里的 "$12,000" 被 $+数字规则当成
    #   商品价格信号放行，进了首页时间线。同 #30（失业救济金 "$2.1
    #   million"）、#31（VPN "$2.99"）、#32（年薪 "$323,000"）、#33
    #   （票房 "$70 million"）一样是新闻标题里的 $ 金额误放。只加
    #   "X price" 形式的大宗商品价格短语（金属、能源、农产品），gate 里
    #   的 $+数字保留，真实商品价格热搜不受影响。---
    r"|(?:copper|gold|silver|platinum|palladium|alumin[iu]m|nickel|zinc|tin|lead|iron\s+ore|crude\s+oil|brent|natural\s+gas|wheat|corn|soybean|soybeans|coffee|cocoa|lithium|cobalt)\s+prices?"
    # --- 2026-11-23 补：第 35 次漏网（未遂，本轮第二遍抓取时 feed 里出现
    #   "musk foundation"，首条新闻是 Fortune "Elon Musk's $16 billion
    #   foundation gave away $400 million in 2025, mostly to another Musk
    #   nonprofit"，基金会捐款新闻，标题里的 "$16 billion / $400 million"
    #   被 $+数字规则当成商品价格信号放行。与 #20/21（warren buffett 捐款
    #   $5.5 billion）同一模式，只是动词是 "gave away" 而非 "donates"，
    #   donat 拦不住。在入库前于 feed 阶段拦下，未进 store。只加
    #   "musk foundation" 与 "gave away $数字" 模式；gate 里的 $+数字保留，
    #   真实价格热搜不受影响。---
    r"|musk\s+foundation|gav(?:e|ing)\s+away\s+\$"
    # --- 2026-11-24 补：第 36 次漏网（本轮 "accountant"，首条新闻是 KTLA
    #   "Los Angeles accountant sentenced for stealing more than $1.7M from
    #   indie films"，影业会计挪用公款被判刑的犯罪新闻，新闻标题里的 "$1.7M"
    #   被 $+数字规则当成商品价格信号，既救回了单字标题规则、又通过了 gate，
    #   进了首页时间线。同 #30（失业救济金诈骗 "$2.1 million"）、#32（年薪
    #   "$323,000"）、#33（票房 "$70 million"）一样是新闻标题里的 $ 金额误放。
    #   两处修：(1) 加职业词 "accountant"（会计职业热搜不是选品信号）与犯罪
    #   判决类词 sentenced/embezzle/steal/stole/fraud/convicted——犯罪新闻里
    #   的涉案金额不是商品价格；(2) 顺手把娱乐行的 film 扩展为 films?，复数
    #   "indie films" 之前从 \bfilm\b 的词界漏过。gate 里的 $+数字保留，
    #   真实价格热搜不受影响。---
    r"|accountant|sentenced|embezzl\w*|stea(?:l|ls|ling)|stol(?:e|en)|fraud|convict(?:ed|ion|ions)?"
    # --- 2026-11-24 补：第 37 次漏网（本轮 "student loans news"，首条新闻是
    #   SILive "NY offers up to $50k in student loan forgiveness — here's who
    #   can apply"，纽约州助学贷款减免新闻，新闻标题里的 "$50k" 被 $+数字规则
    #   当成商品价格信号放行，进了首页时间线。同 #30（失业救济金 "$2.1
    #   million"）、#32（年薪 "$323,000"）一样是新闻标题里的 $ 金额误放。
    #   只加 "student loan(s)" 与 "loan forgiveness"（助学贷款减免新闻不是
    #   选品信号）；gate 里的 $+数字保留，真实价格热搜不受影响。---
    # --- 2026-11-24 补：第 38 次漏网（本轮 "ticket"，首条新闻是 NY Post
    #   "LIRR riders sharing phone location get $8 ticket warnings — despite
    #   claims of no tracking"，长岛铁路乘客因分享位置收 $8 罚单提醒的交通
    #   执法新闻，新闻标题里的 "$8" 被 $+数字规则当成商品价格信号，既救回
    #   了单字标题规则、又通过了 gate，进了首页时间线。同 #30（失业救济金
    #   "$2.1 million"）、#32（年薪 "$323,000"）、#33（票房 "$70
    #   million"）一样是新闻标题里的 $ 金额误放。只加裸词 "ticket"（活动/
    #   交通票务热搜不是选品信号——演唱会票、机票、火车票都不是跨境卖家可
    #   售的实物商品）；gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|ticket"
    r"|student\s+loans?|loan\s+forgiveness"
    # --- 2026-11-24 补：第 41 次漏网（本轮 "natalie portman"，首条新闻是
    #   InStyle 的 Natalie Portman 冬季 loungewear 穿搭文（Oprah 推荐款），
    #   新闻标题里的导购词（shop/fashion/gift guide 类）既救回了人名规则、
    #   又通过了 gate，冲进热点第 7 位。同 #33（bill hader 电影票房新闻）、
    #   #40（lexie hull WNBA 球员生活方式专栏）一样是名人热搜：名人穿搭
    #   导购不是选品信号。只加人名 "natalie portman"；gate 里的导购词保留，
    #   真实产品热搜不受影响。---
    r"|natalie\s+portman"
    # --- 2026-11-25 补：第 42 次漏网（本轮 "dell earnings"，首条新闻是
    #   Trefis "Over Half of Dell's $95 Billion Backlog Waits…"，财报新闻，
    #   新闻标题里的 "$95" 被 $+数字规则当成商品价格信号，既救回了人名规则
    #   （2 词标题 "dell earnings" 命中 GTRENDS_NAME_RE）、又通过了 gate，
    #   冲进热点第 7 位、进了首页时间线。同 #30（失业救济金 "$2.1
    #   million"）、#32（年薪 "$323,000"）、#33（票房 "$70 million"）、
    #   #34（铜价 "$12,000"）、#36（会计挪用 "$1.7M"）一样是新闻标题里的
    #   $ 金额误放。只加裸词 "earnings"——公司财报新闻（Dell/HP/英伟达等
    #   季度财报）是金融新闻，不是选品信号；gate 里的 $+数字保留，真实
    #   商品价格热搜不受影响。代价：极少数以财报新闻为主的产品商热搜
    #   （如 Pop Mart 财报）也会被拦，接受这点损失。---
    r"|earnings"
    # --- 2026-11-25 补：第 43 次漏网（本轮 "boeing 737 max"，首条新闻是
    #   Reuters "China Southern Airlines unit buy 50 Boeing 737-8 aircraft"，
    #   南航子公司订购 50 架波音 737-8 客机的航空业新闻，新闻标题里的商业词
    #   既救回了人名规则、又通过了 gate，冲进热点第 3 位。同 #30（失业救济金
    #   "$2.1 million"）、#32（年薪 "$323,000"）、#33（票房 "$70
    #   million"）、#34（铜价 "$12,000"）、#36（会计挪用 "$1.7M"）一样是
    #   新闻标题里的商业词误放。只加裸词 "boeing"——波音客机是航空器，不
    #   是跨境卖家可售的实物商品；gate 里的商业词保留，真实商品热搜不受
    #   影响。---
    r"|boeing"
    # --- 2026-11-25 补：第 44 次漏网（本轮 "fatima bosch"，首条新闻是
    #   Yahoo "Fátima Bosch embraces romantic pink eyeshadow for an elegant
    #   Miss Universe 2026 beauty look"，环球小姐 2026 冠军的妆容新闻，新闻
    #   标题里的 "beauty" 既救回了人名规则、又通过了 gate，冲进热点第 4 位。
    #   同 #19（jennifer lawrence，Beauty Inc Awards）、#41（natalie
    #   portman，名人穿搭导购）一样是名人热搜：选美冠军妆容新闻不是选品
    #   信号。只加人名 "fatima bosch"；gate 里的 beauty 保留，真实美妆爆款
    #   热搜不受影响。---
    r"|fatima\s+bosch"
    # --- 2026-11-25 补：第 45 次漏网（本轮 "when is thanksgiving 2026"，首条新闻是
    #   WRAL "stores open on thanksgiving"，新闻标题里的 "stores" 通过了 gate，
    #   冲进热点。感恩节日期查询 + 本地门店营业时间新闻，没有商品、没有折扣、
    #   没有需求信号，不是选品信号。同 #29（"costco thanksgiving holiday store
    #   closures"，当时只加了 "store closures" 短语）一样是感恩节门店营业类
    #   热搜的变体。只加 "when is thanksgiving" 固定短语；gate 里的 stores 与
    #   black friday 保留，真实购物季热搜不受影响。---
    r"|when\s+is\s+thanksgiving"
    # --- 2026-11-25 补：第 46 次漏网（本轮 "hailey bieber nyt interview"，首条新闻是
    #   BoF "Hailey Bieber, Rhode, DealBook…"，名人访谈/美妆品牌创始人专访，新闻标题
    #   里的 "dealbook" 含 "deal" 子串，被当成商业信号，既救回了人名规则、又通过
    #   了 gate，冲进热点第 15 位、进了首页时间线。同 #19（jennifer lawrence，
    #   Beauty Inc Awards）、#41（natalie portman，名人穿搭导购）、#44
    #   （fatima bosch，选美冠军妆容）一样是名人热搜：名人访谈不是选品信号。
    #   只加人名 "hailey bieber"；gate 里的 deal 保留，真实折扣/交易热搜不受
    #   影响。---
    r"|hailey\s+bieber"
    # --- 2026-11-25 补：第 47 次漏网（本轮 "vix"，首条新闻是 TradingView
    #   "MKTS: VIX 31.64, +18.6%; NASDAQ -3.47%; S&P -2.4%; DJIA -1.5%; …
    #   WTI $83.50, +1.6%; NVDA -7.18%/$144"，美股市场综述，新闻标题里的
    #   "WTI $83.50"（原油报价）被 $+数字规则当成商品价格信号，既救回了
    #   单字标题规则、又通过了 gate，冲进热点第 15 位、进了首页时间线。
    #   同 #30（失业救济金 "$2.1 million"）、#32（年薪 "$323,000"）、
    #   #33（票房 "$70 million"）、#34（铜价 "$12,000"）、#36（会计
    #   挪用 "$1.7M"）、#42（戴尔财报 "$95 Billion"）一样是新闻标题里
    #   的 $ 金额误放。只加这条市场综述里出现的股指/原油专名
    #   vix / nasdaq / djia / wti——波动率指数、股指与原油基准都是金融
    #   行情，不是选品信号；gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|vix|nasdaq|djia|wti"
    # --- 2026-11-26 补：第 48 次漏网（本轮 "is cvs open on thanksgiving"，首条新闻是
    #   KHOU "Texas stores open on Thanksgiving 2026"，感恩节当天门店营业时间新闻，
    #   新闻标题里的 "stores" 通过了 gate，冲进热点第 20 位。同 #45（"when is
    #   thanksgiving 2026"，WRAL "stores open on thanksgiving"）与 #29（"costco
    #   thanksgiving holiday store closures"）一样是感恩节门店营业类热搜的变体：
    #   节假日门店开门/闭店时间查询没有商品、没有折扣、没有需求信号，不是选品信号。
    #   只加 "open on thanksgiving" 固定短语——"is X open on thanksgiving"、
    #   "stores open on thanksgiving" 等变体一并拦住；gate 里的 stores 与
    #   "thanksgiving sale" 保留，真实购物季热搜不受影响。---
    r"|open\s+on\s+thanksgiving"
    # --- 2026-11-26 补：第 49 次漏网（本轮 "oregon coast"，首条新闻是 KGW
    #   "Cannon Beach man, dog swept by king tide sneaker wave"，海滩突发新闻，
    #   新闻标题里的 "sneaker wave"（一种海岸大浪现象）误触 gate 里的 sneaker
    #   商业词而放行，冲进热点第 16 位。地名热搜没有商品、没有需求信号，不是
    #   选品信号。只加 "oregon coast" 与 "sneaker wave" 两个固定短语；gate
    #   里的 sneaker 保留，真实运动鞋热搜不受影响。---
    r"|oregon\s+coast|sneaker\s+wave"
    # --- 2026-11-26 补：第 50 次漏网（本轮 "trump account for kids"，首条新闻是
    #   Independent Record "Tech billionaire couple gives a total of $22M to
    #   thousands of Montana children"，富豪夫妇向蒙大拿州儿童的"特朗普账户"
    #   （政府儿童储蓄账户计划）捐款 $22M，新闻标题里的 "$22M" 被 $+数字规则当成
    #   商品价格信号，既救回了人名规则（3 词标题命中 GTRENDS_NAME_RE）、又通过
    #   了 gate，进了首页时间线。同 #35（musk foundation gave away $400
    #   million）、#20/21（warren buffett 捐款 $5.5 billion）一样是捐款新闻里
    #   的 $ 金额误放。两处修：(1) 加专名 "trump account"（政府儿童储蓄账户
    #   计划，不是可售商品）；(2) 加捐款固定短语 "gives a total of $"，覆盖
    #   "X gives a total of $Y to …" 式捐款句式；gate 里的 $+数字保留，真实
    #   价格热搜不受影响。---
    r"|trump\s+account|gives?\s+a\s+total\s+of\s+\$"
    # --- 2026-11-27 补：第 51 次漏网（本轮 "loveland"，首条新闻是
    #   Reporter-Herald "Loveland children's museum Black Friday
    #   membership sale"，本地儿童博物馆黑五会员促销新闻，新闻标题里的
    #   "Black Friday ... sale" 通过了 gate，冲进热点第 9 位。地名热搜
    #   没有商品、没有需求信号，不是选品信号。同 #49（"oregon coast"，
    #   地名热搜）一样是地名热搜的变体。只加地名 "loveland" 固定短语；
    #   gate 里的 black friday 与 sale 保留，真实购物季热搜不受影响。---
    r"|loveland"
    # --- 2026-11-27 补：第 52 次漏网（本轮 "fox one"，首条新闻是
    #   Mashable "black-friday-fox-one-streaming-deal-2026"，Fox 流媒体
    #   服务的黑五订阅优惠新闻，新闻标题里的 "Black Friday ... deal"
    #   通过了 gate，冲进热点。流媒体订阅服务不是可售商品、没有选品
    #   信号。同 #51（"loveland"，地名热搜）一样只加固定短语 "fox one"；
    #   gate 里的 black friday 与 deal 保留，真实购物季热搜不受影响。---
    r"|fox\s+one"
    # --- 2026-11-27 补：第 54 次漏网（本轮 "what time does old navy open on
    #   black friday"，首条新闻是 Yahoo Shopping "Old Navy's Black Friday
    #   Sale Has Nearly Everything At Half Off…"，新闻标题里的 "Black Friday
    #   ... Sale" 通过了 gate，冲进热点第 13 位。黑五当天门店开门时间查询
    #   没有商品、没有需求信号，不是选品信号。同 #48（"is cvs open on
    #   thanksgiving"，感恩节门店营业时间）一样是节假日门店营业类热搜的
    #   变体。只加 "open on black friday" 固定短语——"what time does X open
    #   on black friday"、"stores open on black friday" 等变体一并拦住；
    #   gate 里的 black friday 与 sale 保留，真实购物季热搜不受影响。
    #   另：#52 "fox one" 的注释已写但代码行漏加（本轮核查发现），一并补上。---
    r"|open\s+on\s+black\s+friday"
    # --- 2026-11-27 补：第 53 次漏网（本轮 "cox"，首条新闻是
    #   Yahoo Finance "Why Charter Communications Stock Is Back In
    #   Focus After $2 Billion Cost Saving Plan"，Charter 收购 Cox
    #   后的降本计划新闻，新闻标题里的 "$2 Billion" 被 $+数字规则当成
    #   商品价格信号，既救回了单字标题规则、又通过了 gate，冲进热点。
    #   企业并购/降本的 $ 金额不是商品价格。同 #50（"trump account"，
    #   捐款新闻里的 $22M 误放）一样只加固定短语 "cox"；gate 里的
    #   $+数字保留，真实价格热搜不受影响。---
    r"|cox"
    # --- 2026-11-28 补：第 56/57 次漏网（本轮 "mega millions drawing tonight"
    #   与 "united fidelity bank"，首条新闻分别是 Forbes "Mega Millions
    #   Jackpot Rises To $673 Million…"（彩票头奖新闻，标题里的 "$673
    #   Million" 被 $+数字规则当成商品价格信号而放行）与 CNN "Federal
    #   regulators shut $6 billion Indiana lender…"（银行被接管新闻，标题
    #   里的 "$6 billion" 同样被 $+数字规则误放）。彩票开奖与银行接管
    #   都不是选品信号。同 #50（"trump account"，捐款新闻里的 $22M 误放）
    #   与 #53（"cox"，并购新闻里的 $2 Billion 误放）一样只加固定短语
    #   "mega millions" 与 "united fidelity bank"；gate 里的 $+数字保留，
    #   真实价格热搜不受影响。---
    r"|mega\s+millions|united\s+fidelity\s+bank"
    # --- 2026-11-28 补：第 58 次漏网（本轮 "wlfi"，首条新闻是 The Defiant
    #   "World Liberty-linked wallet swaps WETH and METH for $20M in
    #   stablecoins"，特朗普家族关联的 World Liberty Financial 代币钱包换仓
    #   新闻，标题里的 "$20M" 被 $+数字规则当成商品价格信号而放行。加密代币
    #   换仓不是选品信号。同 #50（"trump account"，捐款新闻里的 $22M 误放）
    #   与 #53（"cox"，并购新闻里的 $2 Billion 误放）一样只加固定短语
    #   "wlfi"；gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|wlfi"
    # --- 2026-11-28 补：第 59 次漏网（本轮 "target hours today"，首条新闻是
    #   NBC Chicago "Target, Walmart, TJ Maxx store and mall hours for
    #   Black Friday in the Chicago area"，黑五门店营业时间查询，新闻标题里的
    #   "store ... hours for Black Friday" 通过了 gate，冲进首页时间线与热点。
    #   门店营业时间查询没有商品、没有需求信号，不是选品信号。同 #48（"is
    #   cvs open on thanksgiving"）、#54（"what time does old navy open on
    #   black friday"）一样是节假日门店营业类热搜的变体。只加 "hours today"
    #   与 "store hours" 固定短语——"walmart hours today"、"target store
    #   hours" 等变体一并拦住；gate 里的 black friday 与 store 保留，真实
    #   购物季热搜不受影响。---
    r"|hours\s+today|store\s+hours"
    # --- 2026-11-28 补：第 60 次漏网（未遂，本轮 "julianne hough"，首条新闻是
    #   Glamour "Julianne Hough Dancing With the Stars Fashion"，名人参加《与星
    #   共舞》的穿搭新闻，新闻标题里的 "fashion" 既救回了人名规则、又通过了
    #   gate。名人穿搭新闻不是选品信号，入库前于 feed 阶段拦下，未进 store。
    #   同 #19（jennifer lawrence，Beauty Inc Awards）、#41（natalie
    #   portman，名人穿搭导购）、#44（fatima bosch，选美冠军妆容）一样是
    #   名人热搜。只加人名 "julianne hough"；gate 里的 fashion 保留，真实
    #   时尚爆款热搜不受影响。---
    r"|julianne\s+hough"
    # --- 2026-11-29 补：第 61 次漏网（本轮 "lax"，首条新闻是 Yahoo
    #   "Traveler says a Los Angeles airport bar added 20% to his $120.25
    #   tab, then asked him to tip again"，洛杉矶机场酒吧多收 20% 账单费再
    #   索小费的旅行消费纠纷新闻，新闻标题里的 "$120.25" 被 $+数字规则当成
    #   商品价格信号，既救回了单字标题规则、又通过了 gate，冲进热点第 3 位。
    #   同 #30（失业救济金 "$2.1 million"）、#32（年薪 "$323,000"）、#33
    #   （票房 "$70 million"）、#56/57（彩票 "$673 Million"、银行 "$6
    #   billion"）、#58（代币换仓 "$20M"）一样是新闻标题里的 $ 金额误放。
    #   只加机场代码 "lax"（洛杉矶国际机场代码，机场代码热搜不是选品信号）；
    #   gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|lax"
    # --- 2026-11-29 补：第 62 次漏网（本轮 "trader joe's new mini tote
    #   colors"，首条新闻是 Delish "Trader Joe’s Just Confirmed New $2.99
    #   Mini Totes—But Shoppers Are Divided On The Colors"，Trader Joe's
    #   迷你托特包新色确认文，新闻标题里的 "$2.99" 被 $+数字规则当成商品
    #   价格信号放行，冲进热点第 5 位。同 #30（失业救济金 "$2.1
    #   million"）、#31（VPN "$2.99 a month"）、#56/57（彩票 "$673
    #   Million"、银行 "$6 billion"）、#61（机场酒吧 "$120.25"）一样是
    #   新闻标题里的 $ 金额误放。Trader Joe's 是美国连锁超市，其自有品牌
    #   独家商品（迷你托特包）跨境卖家无法进货、不是选品信号。只加店名
    #   "trader joe"；gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|trader\s+joe"
    # --- 2026-11-29 补：第 63 次漏网（本轮 "radar"，首条新闻是 Reuters
    #   "Sweden's Saab lands $492 million radar order for Ukraine"，瑞典萨博
    #   获乌克兰 4.92 亿美元雷达订单的军工新闻，新闻标题里的 "$492 million"
    #   被 $+数字规则当成商品价格信号，既救回了单字标题规则、又通过了 gate。
    #   同 #30（失业救济金 "$2.1 million"）、#56/57（彩票 "$673 Million"、
    #   银行 "$6 billion"）、#61（机场酒吧 "$120.25"）一样是新闻标题里的
    #   $ 金额误放。军工订单新闻不是选品信号。只加词 "radar"；gate 里的
    #   $+数字保留，真实价格热搜不受影响。---
    r"|radar"
    # --- 2026-11-30 补：第 64 次漏网（本轮 "marshawn lynch"，首条新闻是
    #   Yardbarker "In 2012, Marshawn Lynch paid $3.6 million for a Richmond,
    #   California waterfront home…"，NFL 球星买房的体育/房产新闻，新闻标题里
    #   的 "$3.6 million" 被 $+数字规则当成商品价格信号，既救回了人名规则、
    #   又通过了 gate，冲进热点第 3 位。同 #30（失业救济金 "$2.1 million"）、
    #   #56/57（彩票、银行）、#61（机场酒吧 "$120.25"）、#63（萨博雷达
    #   "$492 million"）一样是新闻标题里的 $ 金额误放。体育明星房产新闻不是
    #   选品信号。只加人名 "marshawn lynch"；gate 里的 $+数字保留，真实价格
    #   热搜不受影响。---
    r"|marshawn\s+lynch"
    # --- 2026-11-30 补：第 65 次漏网（本轮 "bill ackman"，首条新闻是
    #   Motley Fool "billionaire investor Bill Ackman has invested 32% of
    #   Pershing Square's USD20.5 billion stock portfolio in just 3 AI
    #   stocks"，亿万富翁投资者持仓新闻，新闻标题/链接里的 "$20.5 billion"
    #   被 $+数字规则当成商品价格信号。投资大佬持仓新闻不是选品信号。只加
    #   人名 "bill ackman"；gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|bill\s+ackman"
    # --- 2026-11-30 补：第 66 次漏网（本轮 "kourtney kardashian"，首条新闻是
    #   People "Travis Barker says son Rocky loves matching to wear matching
    #   shoes with him"，卡戴珊家族亲子穿搭新闻，新闻标题里的 "shoes"（品类词）
    #   既救回了人名规则、又通过了 gate。名人家族生活方式新闻不是选品信号。
    #   只加姓氏 "kardashian"，覆盖 Kourtney/Kim/Khloé 等全家同类热搜；gate
    #   里的 $+数字保留，真实价格热搜不受影响。---
    r"|kardashian"
    # --- 2026-11-30 补：第 67 次漏网（本轮 "savannah chrisley"，首条新闻是
    #   Yahoo "pregnant savannah chrisley spotted husband"，克里斯利家族
    #   真人秀明星怀孕八卦新闻，不是选品信号。只加姓氏 "chrisley"，覆盖
    #   Savannah/Todd 等全家同类热搜；gate 里的 $+数字保留，真实价格热搜
    #   不受影响。---
    r"|chrisley"
    # --- 2026-11-30 补：第 68 次漏网（本轮 "world liberty financial crypto pool dry"，
    #   首条新闻是 CNBC "Trump family-backed World Liberty had a $105 million
    #   crypto pool that now leaves lenders with almost nothing"，特朗普家族加密
    #   借贷池枯竭新闻，新闻标题里的 "$105 million" 被 $+数字规则当成商品价格
    #   信号，既救回了人名规则、又通过了 gate。同 #30（失业救济金 "$2.1
    #   million"）、#63（萨博雷达 "$492 million"）一样是新闻标题里的 $ 金额误放。
    #   加密金融新闻不是选品信号。只加专名 "world liberty" 及代币名 wlfi/usd1；
    #   gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|world\s+liberty|wlfi|usd1"
    # --- 2026-11-30 补：第 69 次漏网（本轮 "lindblad expeditions"，首条新闻是
    #   WSJ "Condé Nast owner near $2.7 billion deal for cruise operator
    #   Lindblad"，康泰纳仕母公司 27 亿美元收购邮轮运营商 Lindblad 的并购新闻，
    #   新闻标题里的 "$2.7 billion" 被 $+数字规则当成商品价格信号放行。同
    #   #30（失业救济金 "$2.1 million"）、#63（萨博雷达 "$492 million"）、
    #   #68（World Liberty "$105 million"）一样是新闻标题里的 $ 金额误放。
    #   邮轮运营商并购新闻不是选品信号。只加专名 "lindblad"；gate 里的
    #   $+数字保留，真实价格热搜不受影响。---
    r"|lindblad"
    # --- 2026-11-30 补：第 70 次漏网（本轮 "pltr"，首条新闻是 Fool
    #   "Palantir's sales multiple has nearly halved this year, revenue
    #   not the stock did the work"，Palantir 股票估值新闻，新闻标题里的
    #   "sales multiple"（销售倍数，估值指标）被 sale/sales 规则当成商品
    #   销售信号，既救回了单字标题规则、又通过了 gate。同 $+金额误放
    #   一样是金融术语借用了商业词。股票代码/估值新闻不是选品信号。
    #   只加股票代码 "pltr" 及公司名 "palantir"；gate 里的 sale/sales
    #   保留，真实商品销售热搜不受影响。---
    r"|pltr|palantir"
    # --- 2026-12-01 补：第 71 次漏网（本轮 "tax break"，首条新闻是
    #   FastCompany "A new $2,000 tax deduction is available to millions
    #   of Americans, most have no idea it exists"，美国个人所得税减免新闻，
    #   新闻标题里的 "$2,000" 被 $+数字规则当成商品价格信号放行。同 #30、
    #   #63、#68、#69 一样是新闻标题里的 $ 金额误放。美国个税减免不是
    #   选品信号（与跨境卖家相关的关税/增值税政策不受影响，那类标题不含
    #   "tax break / tax deduction" 固定搭配）。只加 "tax break" 及
    #   "tax deduction"；gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|tax\s+break|tax\s+deduction"
    # --- 2026-12-01 补：第 72 次漏网（本轮 "ftc"，首条新闻是 Fortune
    #   "Amazon is cutting checks to millions of customers as part of a
    #   $2.5 billion FTC settlement. Here's who qualifies and how to get
    #   paid"，亚马逊 FTC 和解向消费者赔付新闻，新闻标题里的 "$2.5 billion"
    #   被 $+数字规则当成商品价格信号放行。同 #30、#63、#68、#69、#71
    #   一样是新闻标题里的 $ 金额误放。消费者赔付新闻不是选品信号。
    #   只加 "ftc"；gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|ftc"
    # --- 2026-12-01 补：第 73 次漏网（本轮 "lausd"，首条新闻是 AP
    #   "Los Angeles schools block Google's AI features, consider dropping
    #   tech giant's products"，洛杉矶学区停用谷歌 AI 功能新闻，新闻标题
    #   里的 "products"（科技巨头产品）被当成商品信号，既救回了单字标题
    #   规则、又通过了 gate。同 #70（pltr）一样是新闻借用了商业词。
    #   学区教育科技新闻不是选品信号。只加 "lausd"；gate 里的
    #   product/products 保留，真实商品热搜不受影响。---
    r"|lausd"
    # --- 2026-12-01 补：第 74 次漏网（本轮 "bloom energy"，首条新闻是
    #   Barron's "Bloom Energy Stock Is on Sale After Its Plunge. Wall
    #   Street Is Ready to Pounce"，燃料电池公司 Bloom Energy 的股价估值
    #   新闻，新闻标题里的 "on Sale"（股票便宜了）被 gate 的 sale 规则
    #   当成商品打折信号放行。同 #70（pltr，sales multiple）一样是金融
    #   术语借用了商业词。股票估值新闻不是选品信号。只加公司名
    #   "bloom energy"；gate 里的 sale 保留，真实商品打折热搜不受影响。---
    r"|bloom\s+energy"
    # --- 2026-12-01 补：第 75 次漏网（本轮 "riley thompson"，首条新闻是
    #   Star News Korea "[Breaking News] Riley to leave NC for New York
    #   Mets! Agrees to two-year, $7 million multi-year deal"，棒球投手
    #   Riley Thompson 加盟纽约大都会，合同金额 "$7 million" 被 $+数字规则
    #   当成商品价格信号放行；球队名 Mets 不在球队昵称表里，deny 词无命中，
    #   冲进热点。同 #20/21（warren buffett 捐款 $5.5 billion）、#22
    #   （stefanik 豪宅 $900K）、#33（bill hader 票房 $70 million）一样是
    #   新闻标题里的 $ 金额误放。球员签约新闻不是选品信号。只加人名
    #   "riley thompson"；gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|riley\s+thompson"
    # --- 2026-12-01 补：第 76 次漏网（本轮 "airline"，首条新闻是 Fox News
    #   "Budget airline unleashes $399 'all-you-can-fly' pass…"，廉价航空
    #   $399 无限飞套票新闻，票价 "$399" 被 $+数字规则当成商品价格信号
    #   放行，冲进热点。同 #30、#63、#68、#69、#71、#72 一样是新闻标题里
    #   的 $ 金额误放。机票套票是旅游出行新闻，不是选品信号。只加
    #   "airline"；gate 里的 $+数字保留，真实价格热搜不受影响。代价：
    #   airline-approved 行李箱等含 airline 的商品热搜也会被拦，接受这点
    #   损失，行李箱信号仍可经其余 36 个源进来。---
    r"|airline"
    # --- 2026-12-01 补：第 77 次漏网（本轮 "qatar airways"，首条新闻是
    #   Deep Arrival "Qatar Airways Black Friday Sale…"，卡塔尔航空黑五
    #   机票促销新闻，标题里的 "Sale" 被 gate 的 sale 规则当成商品打折
    #   信号放行，冲进热点。同 #76（airline $399 无限飞套票）一样是航空
    #   出行新闻，不是选品信号。只加 "qatar airways"；gate 里的 sale 保
    #   留，真实商品打折热搜不受影响。---
    r"|qatar\s+airways"
    # --- 2026-12-01 补：第 79 次漏网（本轮 "united states immigration
    #   and customs enforcement"，首条新闻是 ABC7 "ICE agents drag man
    #   from Lamont, California grocery store in viral video"，ICE 执法
    #   新闻，新闻标题里的 "grocery store"（杂货店是事发地点）被 gate
    #   的 store 规则当成零售店信号放行。注意这是第 78 次漏网同一条
    #   新闻：上轮热搜词是 "videos"，只拦了 video/videos 单字标题，
    #   本轮换了热搜词又漏进来。移民执法新闻不是选品信号。只加
    #   "immigration"；gate 里的 store 保留，真实零售店热搜不受影响。---
    r"|immigration"
    # --- 2026-12-02 补：第 80 次漏网（本轮 "inheritance"，首条新闻是
    #   "Everyone wants a piece of agentic shopping"，标题里的 "shopping"
    #   被 gate 的 shopping 规则当成商品信号放行，单字标题规则被救回。
    #   遗产继承新闻不是选品信号。只加 "inheritance"；gate 里的
    #   shopping 保留，真实购物热搜不受影响。---
    r"|inheritance"
    # --- 2026-12-02 补：第 81 次漏网（本轮 "pamela anderson"，首条新闻是
    #   WWD "pamela anderson vivienne westwood dress fashion awards"，
    #   标题里的 "fashion" 被 gate 的 fashion 规则当成商品信号放行，
    #   人名规则被救回，冲进热点第 5 名。明星红毯时尚新闻不是选品信号。
    #   只加 "pamela anderson"；gate 里的 fashion 保留，真实时尚商品
    #   热搜不受影响。---
    r"|pamela\s+anderson"
    # --- 2026-12-02 补：第 82 次漏网（本轮 "surcharge"，首条新闻是
    #   The Sun "walmart kroger surcharge shopping ems services west
    #   virginia"，标题里的 "shopping" 被 gate 的 shopping 规则当成
    #   商品信号放行，冲进热点第 18 名。超市附加费新闻不是选品信号。
    #   只加 "surcharge"；gate 里的 shopping 保留，真实购物热搜不受影响。---
    r"|surcharge"
    # --- 2026-12-02 补：第 83 次漏网（本轮 "elon musk net worth"，首条
    #   新闻是 Economic Times "top of the money pile… elon musk still
    #   dwarfs everyone"，身家/富豪榜新闻不是选品信号，冲进热点第 19 名。
    #   只加 "elon musk"；代价：含该人名的商品热搜也会被拦，接受这点；
    #   gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|elon\s+musk"
    # --- 2026-12-02 补：第 84 次漏网（本轮 "claire foy"，首条新闻是
    #   Red Carpet Fashion Awards "gemma chan gives ladylike dressing
    #   an edge at the gotham film awards"，标题里的 "fashion" 被 gate
    #   的 fashion 规则当成商品信号放行。明星红毯时尚新闻不是选品信号。
    #   只加 "claire foy"；gate 里的 fashion 保留，真实时尚商品
    #   热搜不受影响。---
    r"|claire\s+foy"
    # --- 2026-12-02 补：第 85 次漏网（本轮 "singapore airlines"，首条新闻是
    #   WSJ "Singapore Airlines to Invest Up to $940.7M in Struggling Air
    #   India"，航司投资印度航空的新闻，标题里的 "$940.7M" 被 gate 的 $+数字
    #   规则当成商品价格信号放行。注意 #76 只加了 "airline"（\b 词界），拦不住
    #   复数 "airlines"。航空出行/航司投资新闻不是选品信号。只加
    #   "singapore airlines"；gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|singapore\s+airlines"
    # --- 2026-12-02 补：第 86 次漏网（本轮 "average monthly social security
    #   benefit"，首条新闻是 Cronista "Confirmed Payments: Retirees Could
    #   Receive Up to $5,358 a Month in 2027 If They Meet This Requirement"，
    #   美国社保退休金发放新闻，标题里的 "$5,358" 被 gate 的 $+数字规则当成
    #   商品价格信号放行，本轮在入库前拦住。美国社保/退休金新闻不是选品信号。
    #   只加 "social security"；gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|social\s+security"
    # --- 2026-12-03 补：第 87 次漏网（本轮 "coinbase"，链接文章是 Virtune
    #   调整加密指数、加仓 SHIB/PEPE 的新闻，加密货币交易所/指数新闻不是
    #   跨境选品信号。本轮在生成后、推送前拦住，线上未出现。只加 "coinbase"。---
    r"|coinbase"
    # --- 2026-12-03 补：第 88 次漏网（本轮 "ethereum price"，首条新闻是
    #   BloomingBit 以太坊价格新闻，标题里的 "$+数字" 被 gate 的 $+数字
    #   规则当成商品价格信号放行，本轮在生成后、推送前拦住，线上未出现。
    #   加密货币价格新闻不是跨境选品信号。只加 "ethereum"；gate 里的
    #   $+数字保留，真实价格热搜不受影响。---
    r"|ethereum"
    # --- 2026-12-03 补：第 89 次漏网（本轮 "stake"，首条新闻是
    #   WSJ "Safran Agrees to $4 Billion Deal to Buy Night-Vision Goggle
    #   Maker Theon"，法国军工巨头赛峰收购夜视仪制造商 Theon 的并购新闻，
    #   标题里的 "$4 Billion" 被 gate 的 $+数字规则当成商品价格信号放行，
    #   本轮在入库前拦住。军工并购新闻不是跨境选品信号。只加 "stake"；
    #   gate 里的 $+数字保留，真实价格热搜不受影响。---
    r"|stake"
    # --- 2026-12-04 补：第 90 次漏网（本轮 "kristi noem"，首条新闻是
    #   People "kristi noem finalizes divorce and secures usd500k
    #   settlement from husband bryon noem after 34 years of marriage"，
    #   美国政客离婚分财产新闻，标题里的 "$500k" 被 gate 的 $+数字规则
    #   当成商品价格信号放行，冲进热点第 11 名。政客私生活新闻不是选品
    #   信号。只加 "kristi noem"；gate 里的 $+数字保留，真实价格热搜
    #   不受影响。---
    r"|kristi\s+noem"
    # --- 2026-12-04 补：第 91 次漏网（本轮 "nitrous"，首条新闻是 Fox5
    #   San Diego "san diego smokers nitrous oxide lawsuit"，笑气滥用
    #   诉讼新闻，不是选品信号，本轮进首页时间线。只加 "nitrous"；代价：
    #   含该词的商品热搜（如奶油气弹）也会被拦，接受这点。---
    r"|nitrous"
    # --- 2026-12-04 补：第 92 次漏网（本轮 "jensen huang security
    #   clearance"，首条新闻是 CNN "jensen huang high-level security
    #   clearance"，英伟达 CEO 获高级别安全许可的政治新闻，不是选品
    #   信号，本轮冲进热点第 11 名。只加 "jensen huang"；代价：含该
    #   词的商品热搜（如英伟达显卡）也会被拦，接受这点（同 #83 elon musk
    #   的处理）。---
    r"|jensen\s+huang"
    # --- 2026-12-04 补：第 93 次漏网（本轮 "hilary duff"，首条新闻是
    #   Cosmopolitan "hilary duff gift guide"，明星礼物指南，不是选品
    #   信号，本轮冲进热点第 10 名。只加 "hilary duff"；代价：含该
    #   词的商品热搜也会被拦，接受这点。---
    r"|hilary\s+duff"
    # --- 2026-12-05 补：第 94 次漏网（本轮 "martha stewart"，首条新闻是
    #   Yahoo Lifestyle "kohls 10 martha stewart dog products"，明星同名
    #   宠物用品导购，不是选品信号，本轮进首页时间线与热点。只加 "martha
    #   stewart"；代价：含该词的商品热搜也会被拦，接受这点。---
    r"|martha\s+stewart"
    # --- 2026-12-05 补：第 95 次漏网（本轮 L.L.Bean 一组两条："ll bean
    #   stores"，首条新闻是 Nacional "where is ll bean opening new
    #   stores 2027"，零售商 2027 年新开门店扩张新闻，标题里的 "stores"
    #   被 gate 当成商品信号放行，冲进热点第 8 名；"l.l.bean"，首条新闻
    #   是 Yahoo Finance "l l bean exits entire..." 公司业务新闻，冲进
    #   热点第 11 名。零售商门店扩张/公司业务新闻不是选品信号。只加
    #   "l.l.bean / ll bean"（\b 词界，避免 "well bean" 这类误伤）；
    #   代价：含该词的商品热搜也会被拦，接受这点。---
    r"|\bl\.?l\.?\s*bean\b"
    # --- 2026-12-05 补：第 96 次漏网（本轮 "jaden smith"，首条新闻是
    #   WWD "best shoes 2026 fnaas red carpet photos"，明星红毯鞋款图集，
    #   不是选品信号，本轮冲进热点第 1 名。只加 "jaden smith"；代价：含该
    #   词的商品热搜也会被拦，接受这点。---
    r"|jaden\s+smith"
    # --- 2026-12-06 补：第 97 次漏网（本轮 "jeff bezos"，首条新闻是
    #   CBS "jeff bezos lauren sanchez miami-dade homeless trust 5
    #   million grant"，慈善捐款新闻，标题里的 "$5 million" 被 gate 当成
    #   金额信号放行，冲进热点。只加 "jeff bezos"；代价：含该词的商品
    #   热搜也会被拦，接受这点。---
    r"|jeff\s+bezos"
    # --- 2026-12-07 补：第 98 次漏网（本轮 "taylor swift toy story 5
    #   black dress"，首条新闻是 People "taylor swift wears black
    #   dress at toy story 5 la event"，明星红毯八卦，不是选品信号，
    #   本轮进首页时间线。只加 "taylor swift"；代价：含该词的商品
    #   热搜也会被拦，接受这点。---
    r"|taylor\s+swift"
    # --- 2026-12-07 补：第 99 次漏网（本轮 "polymarket"，首条新闻是
    #   Rotowire "polymarket washington promo code"，预测市场博彩推广码
    #   文章，不是选品信号，本轮冲进热点第 6 名。只加 "polymarket"；代价：
    #   含该词的商品热搜也会被拦，接受这点。---
    r"|polymarket"
    # --- 2026-12-07 补：第 100 次漏网（本轮 "tiktok settlement funds
    #   washington makeover"，首条新闻是 NYT "Trump Administration Used
    #   $300 Million TikTok Settlement to Fund D.C. Makeover"，政治新闻，
    #   标题里的 "$300 Million" 被 gate 当成金额信号放行（与第 97 次
    #   jeff bezos 同一系统性原因：$+数字门槛）。只加 "tiktok settlement"；
    #   代价：含该词的商品热搜也会被拦，接受这点。---
    r"|tiktok\s+settlement"
    # --- 2026-12-07 补：第 101 次漏网（本轮 "crwv"，首条新闻是 Quiver
    #   Quantitative "CoreWeave Plans $3 Billion Stock and Warrant
    #   Offering"，CoreWeave 股票发行新闻，标题里的 "$3 Billion" 被 gate
    #   当成金额信号放行（与第 97、100 次同一系统性原因：$+数字门槛），
    #   单字标题规则也被 "$3 Billion" 救回，冲进热点第 1 名。只加
    #   "crwv / coreweave"；代价：含该词的商品热搜也会被拦，接受这点。---
    r"|crwv|coreweave"
    # --- 2026-12-08 补：第 102 次漏网（本轮 "u.s. federal deficit stimulus
    #   economy"，首条新闻是 Fortune 美国经济增长/GDP/联邦预算赤字文章，
    #   宏观经济新闻，不是选品信号，本轮冲进热点第 5 名。只加
    #   "federal deficit"；代价：含该词的商品热搜也会被拦，接受这点。---
    r"|federal\s+deficit"
    # --- 2026-12-08 补：第 103 次漏网（本轮 "irs federal scholarship tax
    #   credit 2027"，首条新闻是 Yahoo Finance 联邦奖学金税收抵免文章，
    #   标题里的金额（URL 含 worth-up-to-1700）被 gate 当成金额信号放行
    #   （与第 97、100、101 次同一系统性原因：$+数字门槛），本轮冲进热点
    #   第 6 名。只加 "scholarship tax credit"；代价：含该词的商品热搜
    #   也会被拦，接受这点。---
    r"|scholarship\s+tax\s+credit"
    # --- 2026-12-08 补：第 104 次漏网（本轮 "north west"，首条新闻是
    #   People "North West Says She Went to Fashion School"，明星子女
    #   八卦，不是选品信号，新闻里的 "fashion" 把人名规则救回又通过了
    #   gate，本轮进首页时间线。只加 "north west"；代价：含该词的商品
    #   热搜也会被拦，接受这点。---
    r"|north\s+west"
    # --- 2026-12-08 补：第 105 次漏网（本轮 "nvidia 5 year share
    #   forecast"，首条新闻是 Yahoo Finance 英伟达 5 万亿美元市值预测，
    #   股票预测新闻，不是选品信号，金额被 gate 放行。只加
    #   "share forecast"；代价：含该词的商品热搜也会被拦，接受。---
    r"|share\s+forecast"
    # --- 2026-12-08 补：第 106 次漏网（本轮 "magnolia cove north
    #   carolina"，首条新闻是 Fox News 北卡 HOA 2500 美元费用纠纷，
    #   房产/HOA 新闻，不是选品信号，金额被 gate 放行。只加
    #   "magnolia cove"；代价：含该词的商品热搜也会被拦，接受。---
    r"|magnolia\s+cove"
    # --- 2026-12-09 补：第 107 次漏网（本轮 "nvidia gtx 970 resistor
    #   mod"，首条新闻是 Tom's Hardware 改电阻把 GTX 970 显存翻倍，
    #   硬件改装新闻，不是选品信号，URL 里 usd30 金额被 gate 放行。
    #   只加 "resistor mod"；代价：含该词的商品热搜也会被拦，接受。---
    r"|resistor\s+mod"
    # --- 2026-12-09 补：第 108 次漏网（本轮 "avengers endgame"，首条新闻是
    #   Yahoo 电影票房文章，影视新闻，不是选品信号。只加
    #   "avengers endgame"；代价：含该词的商品热搜也会被拦，接受。---
    r"|avengers\s+endgame"
    # --- 2026-12-09 补：第 109 次漏网（本轮 "floyd mayweather"，首条
    #   新闻是 Yahoo Entertainment 名人八卦，金额被 gate 放行，
    #   不是选品信号。只加 "floyd mayweather"；代价：含该词的商品
    #   热搜也会被拦，接受。---
    r"|floyd\s+mayweather"
    # --- 2026-12-10 补：第 110 次漏网（本轮 "princess diana revenge
    #   dress"，首条新闻是 NYT 戴安娜王妃“复仇裙”拍卖文章，名人
    #   时尚史新闻，dress 类目词被 gate 放行，不是选品信号。只加
    #   "princess diana"；代价：含该词的商品热搜也会被拦，接受。---
    r"|princess\s+diana"
    # --- 2026-12-10 补：第 111 次漏网（本轮 "red lobster feast"，首条
    #   新闻是 Southern Living 红龙虾餐厅大餐促销文章，餐饮促销，
    #   不是选品信号。只加 "red lobster"；代价：含该词的商品热搜
    #   也会被拦，接受这点。---
    r"|red\s+lobster"
    # --- 2026-12-10 补：第 112 次漏网（本轮 "david letterman"，首条
    #   新闻是 Artsy 艺术品页，名人艺术品，不是选品信号。只加
    #   "david letterman"；代价：含该词的商品热搜也会被拦，接受。---
    r"|david\s+letterman"
    # --- 2026-12-10 补：第 113 次漏网（本轮 "loans"，首条新闻是
    #   Hawaii News Now HECO 获 30 亿美元联邦贷款升级电网，能源/金融
    #   新闻，金额被 gate 放行，不是选品信号。只加 "federal loan"；
    #   代价：含该词的商品热搜也会被拦，接受。---
    r"|federal\s+loan"
    # --- 2026-12-10 补：第 114 次漏网（本轮 "taxes"，首条新闻是
    #   Fox Business Mamdani 推 80 亿美元向富人加税，政治/税收新闻，
    #   金额被 gate 放行，不是选品信号。只加 "tax the rich"；
    #   代价：含该词的商品热搜也会被拦，接受这点。---
    r"|tax\s+the\s+rich"
    # --- 2026-12-10 补：第 115 次漏网（本轮 "apple iphone settlement"，首条
    #   新闻是 Yahoo Finance Apple 或向 iPhone 用户赔付最高 95 美元，集体
    #   和解/索赔新闻，金额被 gate 放行，冲进热点第 1 名，不是选品信号。
    #   只加 "iphone settlement"；代价：含该词的商品热搜也会被拦，接受。---
    r"|iphone\s+settlement"
    # --- 2026-12-10 补：第 116 次漏网（本轮 "fortune feimster"，首条新闻是
    #   Complex 名人离婚和解八卦，不是选品信号，冲进热点第 2 名。只加
    #   "fortune feimster"；代价：含该词的商品热搜也会被拦，接受。---
    r"|fortune\s+feimster"
    # --- 2026-12-10 补：第 117 次漏网（本轮 "ticketmaster"，首条新闻是
    #   News12 Brooklyn Nets 与 Ticketmaster 给 10 名儿童假期购物慈善
    #   新闻，holiday shopping 被 gate 放行，不是选品信号。只加
    #   "ticketmaster"；代价：含该词的商品热搜也会被拦，接受。---
    r"|ticketmaster"
    # --- 2026-12-11 补：第 118 次漏网（本轮 "usmint"，首条新闻是
    #   CoinNews 250 枚 July 4th 银质 25 美分硬币拍出 473 万美元，
    #   钱币收藏/拍卖新闻，金额被 gate 放行，不是选品信号。只加
    #   "usmint"；代价：含该词的商品热搜也会被拦，接受。---
    r"|usmint"
    # --- 2026-12-11 补：第 119 次漏网（本轮 "rob ezell"，首条新闻是
    #   stltoday 本地商业版文章，人名热搜，不是选品信号，进首页时间线
    #   与热点页。只加 "rob ezell"；代价：含该词的商品热搜也会被拦，接受。---
    r"|rob\s+ezell"
    # --- 2026-12-12 补：第 120 次漏网（本轮 "cboe volatility index"，首条新闻是
    #   Yahoo Finance 美股抛售、英伟达下跌文章，股市新闻，不是选品信号，
    #   金额被 gate 放行，本轮冲进首页精选第 8 名。只加 "cboe volatility
    #   index"；代价：含该词的商品热搜也会被拦，接受。---
    r"|cboe\s+volatility\s+index"
    # --- 2026-12-12 补：第 121 次漏网（本轮 "toys"，首条新闻是
    #   ABC News 4 "Toys for Tots aims to collect 140k gifts for
    #   children..."，地方慈善捐赠活动，不是选品信号，标题类目词
    #   toys 被 gate 放行，进热点页。只加 "toys for tots"，不拦
    #   toys 品类本身；代价：含该词的商品热搜也会被拦，接受。---
    r"|toys\s+for\s+tots"
    # --- 2026-12-12 补：第 122 次漏网（本轮 "gal gadot"，首条新闻是
    #   CBR Anthony Mackie / Gal Gadot 电影 Triple 9 相关文章，娱乐
    #   人名热搜，不是选品信号，进首页与热点页。只加 "gal gadot"；
    #   代价：含该词的商品热搜也会被拦，接受。---
    r"|gal\s+gadot"
    # --- 2026-12-12 补：第 123 次漏网（本轮 "cruise"，首条新闻是
    #   Seattle Times Carnival 邮轮公司因废水违规付 1010 万美元，
    #   旅游/环保罚款新闻，不是选品信号，金额 $10.1M 被 gate 放行，
    #   冲进热点第 1 名。只加 "wastewater"，不拦 cruise 本身；
    #   代价：含该词的商品热搜也会被拦，接受。---
    r"|wastewater"
    # --- 2026-12-13 补：第 124 次漏网（本轮 "ifc"，首条新闻是
    #   Punch "World Bank mobilises $5.8bn for Nigeria"，国际金融
    #   筹资新闻，不是选品信号，金额 $5.8bn 被 gate 放行；重抓时
    #   首条新闻换成 Nairametrics "IFC pushes for private capital
    #   to close Nigeria's $100 billion MSME gap"，不含 world bank，
    #   故同时加 "ifc" 本身；代价：含该词的商品热搜也会被拦，接受。---
    r"|world\s+bank|ifc"
    # --- 2026-12-13 补：第 125 次漏网（本轮 "schd"，首条新闻是
    #   Yahoo Finance "SCHD Just Extended Its Dividend Streak"，
    #   股息 ETF 新闻，不是选品信号。只加 "schd / dividend streak"；
    #   代价：含该词的商品热搜也会被拦，接受。---
    r"|schd|dividend\s+streak"
    # --- 2026-12-13 补：第 126 次漏网（本轮 "sndk"，首条新闻是
    #   Yahoo Finance "Here's How $1,000 Invested in SanDisk..."，
    #   股票投资新闻，不是选品信号，金额 $1,000 被 gate 放行。
    #   只加 ticker "sndk"，不拦 sandisk 本身；
    #   代价：含该词的商品热搜也会被拦，接受。---
    r"|sndk"
    # --- 2026-12-14 补：第 127 次漏网（本轮 "asts"，首条新闻是
    #   Barchart "It's Time for Investors to Reevaluate AST SpaceMobile
    #   Stock With $1 Billion in Revenue on the Table"，卫星通信股
    #   投资新闻，不是选品信号，金额 $1 Billion 被 gate 放行。
    #   只加 ticker "asts / ast spacemobile"；代价：含该词的商品
    #   热搜也会被拦，接受。---
    r"|asts|ast\s+spacemobile"
    # --- 2026-12-14 补：第 128 次漏网（本轮 "nbis"，首条新闻是
    #   Yahoo Finance "Nebius Group (NBIS) Draws Investigation"，
    #   股票调查新闻，不是选品信号。只加 ticker "nbis / nebius"；
    #   代价：含该词的商品热搜也会被拦，接受。---
    r"|nbis|nebius"
    # --- 2026-12-15 补：第 129 次漏网（本轮 "teslarati"，首条新闻是
    #   Yahoo Finance "Musk calls Tesla Christmas release..."，Tesla
    #   电动车/股票新闻，不是选品信号，christmas/release 救回单字规则。
    #   只加 "teslarati"；代价：含该词的商品热搜也会被拦，接受。---
    r"|teslarati"
    # --- 2026-12-15 补：第 130 次漏网（本轮 "sydney sweeney"，首条新闻是
    #   InStyle 明星黑色蕾丝内衣节日广告文章，娱乐名人穿搭新闻，
    #   不是选品信号，进 gtrends feed。只加 "sydney sweeney"；
    #   代价：含该词的商品热搜也会被拦，接受。---
    r"|sydney\s+sweeney"
    # --- 2026-12-15 补：第 131 次漏网（本轮 "mar a lago"，特朗普庄园
    #   政治/地产新闻，不是选品信号，进 gtrends feed。只加
    #   "mar a lago"；代价：含该词的商品热搜也会被拦，接受。---
    r"|mar\s+a\s+lago"
    # --- 2026-12-15 补：第 132 次漏网（本轮 "kevin o'leary"，首条新闻是
    #   Fortune 住房/房贷利率/AI 文章，名人财经新闻，不是选品信号，
    #   进 gtrends feed。只加 "kevin o'leary"；代价：含该词的商品
    #   热搜也会被拦，接受。---
    r"|kevin\s+o'?leary"
    # --- 2026-12-15 补：第 133 次漏网（本轮 "kodansha"，首条新闻是
    #   toy-people 漫画出版商相关文章，出版/娱乐新闻，不是选品
    #   信号，进 gtrends feed。只加 "kodansha"；代价：含该词的
    #   商品热搜也会被拦，接受。---
    r"|kodansha"
    # --- 2026-12-16 补：第 134 次漏网（本轮 "otto warmbier"，首条新闻是
    #   NK News 温比尔家属再获 327 万美元朝鲜关联资金，时政/法律新闻，
    #   不是选品信号，金额被 gate 放行，进 gtrends feed。只加
    #   "otto warmbier"；代价：含该词的商品热搜也会被拦，接受。---
    r"|otto\s+warmbier"
    # --- 2026-12-16 补：第 135 次漏网（本轮 "mackenzie scott"，首条新闻是
    #   AP News Mackenzie Scott 向食物银行捐赠的慈善新闻，不是选品
    #   信号，进首页时间线。只加 "mackenzie scott"；代价：含该词的商品
    #   热搜也会被拦，接受。---
    r"|mackenzie\s+scott"
    # --- 2026-12-16 补：第 136 次漏网（本轮 "cael sanderson"，首条新闻是
    #   247Sports 摔跤教练挑战与奖金新闻，不是选品信号，金额被 gate
    #   放行，进首页时间线。只加 "cael sanderson"；代价：含该词的商品
    #   热搜也会被拦，接受。---
    r"|cael\s+sanderson"
    # --- 2026-12-16 补：第 137 次漏网（本轮 "tracy morgan"，首条新闻是
    #   AV Club 剧集影评，影视/明星新闻，不是选品信号，进 gtrends
    #   feed。只加 "tracy morgan"；代价：含该词的商品热搜也会被拦，
    #   接受。---
    r"|tracy\s+morgan"
    # --- 2026-12-16 补：第 138 次漏网（本轮 "lindsey vonn net worth"，
    #   首条新闻是 Fortune 滑雪运动员 Lindsey Vonn 1600 万美元身家文章，
    #   名人身家新闻，金额被 gate 放行，冲进热点第 12 名，不是选品信号。
    #   只加 "lindsey vonn"；代价：含该词的商品热搜也会被拦，接受。---
    r"|lindsey\s+vonn"
    # --- 2026-12-16 补：第 139 次漏网（本轮 "micron"，首条新闻是 CNBC
    #   Apple-Micron 内存供应协议，芯片/股票新闻，不是选品信号，本轮
    #   进热点。只加 "micron"；代价：含该词的商品热搜也会被拦，接受。---
    r"|micron"
    # --- 2026-12-17 补：第 140 次漏网（本轮 "palmer luckey"，首条新闻是
    #   Yahoo Finance Palmer Luckey 100 亿美元银行万亿野心，金融/名人新闻，
    #   金额被 gate 放行，不是选品信号。只加 "palmer luckey"；代价：含该词
    #   的商品热搜也会被拦，接受。---
    r"|palmer\s+luckey"
    # --- 2026-12-17 补：第 141 次漏网（本轮 "henry cuellar house ethics"，
    #   首条新闻是 CBS News 众议院道德委员会 Henry Cuellar 报告，政治新闻，
    #   不是选品信号。只加 "henry cuellar"；代价：含该词的商品热搜也会被拦，
    #   接受。---
    r"|henry\s+cuellar"
    # --- 2026-12-18 补：第 142 次漏网（本轮 "florida lottery"，首条新闻是
    #   Miami Herald 佛州彩票新闻，彩票新闻，不是选品信号。只加
    #   "florida lottery"；代价：含该词的商品热搜也会被拦，接受。---
    r"|florida\s+lottery"
    # --- 2026-12-18 补：第 143 次漏网（本轮 "apple settlement claim"，首条
    #   新闻是 Yahoo Tech iPhone 用户可索赔最高 95 美元 Apple 集体和解，
    #   索赔新闻，金额被 gate 放行，不是选品信号。只加 "apple settlement"
    #   （此前 iphone settlement 拦不住此变体）；代价：含该词的商品热搜
    #   也会被拦，接受。---
    r"|apple\s+settlement"
    # --- 2026-12-19 补：第 144 次漏网（本轮 "nvidia share price outlook
    #   2031"，首条新闻是 Motley Fool 5000 美元投资 Nvidia 预测，股价/
    #   投资新闻，金额被 gate 放行，不是选品信号。只加
    #   "nvidia share price"；代价：含该词的商品热搜也会被拦，接受。---
    r"|nvidia\s+share\s+price"
    # --- 2026-12-19 补：第 145 次漏网（本轮 "drew barrymore"，首条新闻是
    #   Parade Walmart Beautiful by Drew Barrymore 石器派盘购物文，
    #   明星人名热搜标题对卖家无选品信息，shopping/walmart 被 gate
    #   放行，冲进热点第 2 名。只加 "drew barrymore"；代价：含该词的
    #   商品热搜也会被拦，接受这点。---
    r"|drew\s+barrymore"
    # --- 2026-12-19 补：第 146 次漏网（本轮 "peter thiel"，首条新闻是
    #   Robb Report 明星豪宅地产盘点，金额/地产被 gate 放行，不是选品
    #   信号。只加 "peter thiel"；代价：含该词的商品热搜也会被拦，接受。---
    r"|peter\s+thiel"
    # --- 2026-12-19 补：第 147 次漏网（本轮 "nvidia investment returns
    #   by 2027"，首条新闻是 Motley Fool Nvidia 股价/投资回报预测，
    #   投资新闻，不是选品信号。只加 "nvidia investment"；代价：含该词
    #   的商品热搜也会被拦，接受。---
    r"|nvidia\s+investment"
    # --- 2026-12-20 补：第 148 次漏网（本轮 "sugar cookie recipe"，
    #   首条新闻是 Yahoo Shopping 亚马逊大促购物文，标题里的 sale/deals
    #   被 gate 放行。食谱热搜不是选品信号。只加 "sugar cookie"；
    #   代价：含该词的商品热搜也会被拦，接受。---
    r"|sugar\s+cookie"
    # --- 2026-12-21 补：第 149 次漏网（本轮 "s&p 500 retirement wave
    #   risk"，首条新闻是 MarketWatch 标普500指数基金退休潮风险，
    #   投资/退休新闻，不是选品信号，金额被 gate 放行。只加
    #   "retirement wave"；代价：含该词的商品热搜也会被拦，接受。---
    r"|retirement\s+wave"
    # --- 2026-12-22 补：第 150 次漏网（本轮 "capital one cars.com
    #   acquisition"，首条新闻是 Yahoo Finance Capital One 9.93 亿美元
    #   收购 Cars.com，金融并购新闻，不是选品信号，金额/buy 被 gate
    #   放行。只加 "capital one"；代价：含该词的商品热搜也会被拦，接受。---
    r"|capital\s+one"
    # --- 2026-12-22 补：第 151 次漏网（本轮 "clavicular"，首条新闻是
    #   NYT 网红 Clavicular 强奸指控出庭新闻，冲进热点第 7 名。网红
    #   刑事案件新闻不是选品信号。只加 "clavicular"；代价：含该词的
    #   商品热搜也会被拦，接受。---
    r"|clavicular"
    # --- 2026-12-22 补：第 152 次漏网（本轮 "mark cuban"，首条新闻是
    #   247WallSt Mark Cuban 1990 年卖公司后 200 万美元投资故事，投资/
    #   理财新闻，金额被 gate 放行，不是选品信号。只加 "mark cuban"；
    #   代价：含该词的商品热搜也会被拦，接受。---
    r"|mark\s+cuban"
    # --- 2026-12-22 补：第 153 次漏网（本轮 "peyton manning"，首条新闻是
    #   Fox News 体育/名人 feud 新闻，45 万美元金额被 gate 放行，不是选品
    #   信号。只加 "peyton manning"；代价：含该词的商品热搜也会被拦，接受。---
    r"|peyton\s+manning"
    # --- 2026-12-23 补：第 154 次漏网（本轮 "2027 fed rate hike
    #   forecast"，首条新闻是 National Mortgage Professional 房贷
    #   预测文章，宏观金融/房贷新闻，金额被 gate 放行，不是选品
    #   信号。只加 "fed rate hike"；代价：含该词的商品热搜也会被
    #   拦，接受。---
    r"|fed\s+rate\s+hike"
    # --- 2026-12-23 补：第 155 次漏网（本轮 "artificial intelligence
    #   financial institution hacks"，首条新闻是 Futurism 银行遭
    #   网络攻击损失 2.35 亿美元，金融/网络安全新闻，金额被 gate
    #   放行，不是选品信号。只加 "financial institution hacks"；
    #   代价：含该词的商品热搜也会被拦，接受。---
    r"|financial\s+institution\s+hacks"
    # --- 2026-12-23 补：第 156 次漏网（本轮 "shilo sanders"，首条新闻是
    #   USA Today Shilo Sanders 破产审判/大学橄榄球体育新闻，不是选品
    #   信号，进 gtrends feed。只加 "shilo sanders"；代价：含该词的商品
    #   热搜也会被拦，接受。---
    r"|shilo\s+sanders"
    # --- 2026-12-23 补：第 157 次漏网（本轮 "ea"，首条新闻是
    #   The Inventory EA Play 12个月 Xbox 会员促销，游戏订阅促销，
    #   不是选品信号，进 gtrends feed。只加 "ea play"；代价：含该词
    #   的商品热搜也会被拦，接受。---
    r"|ea\s+play"
    # --- 2026-12-23 补：第 158 次漏网（本轮 "economic calendar"，
    #   首条新闻是 moomoo PPI/零售销售/鹰派美联储，宏观金融日历，
    #   不是选品信号，进 gtrends feed。只加 "economic calendar"。---
    r"|economic\s+calendar"
    # --- 2026-12-24 补：第 159 次漏网（本轮 "bre tiesi before"，首条新闻是
    #   The Tab 网红 Bre Tiesi 花费逾 10 万美元整形改造外貌，金额 "$100k"
    #   被 gate 的 $+数字规则当成商品价格信号放行，冲进热点第 8 名。
    #   网红整形八卦不是选品信号。只加 "bre tiesi"；gate 里的 $+数字
    #   保留，真实价格热搜不受影响。---
    r"|bre\s+tiesi"
    # --- 2026-12-24 补：第 160 次漏网（本轮 "bet365"，首条新闻是
    #   RotoWire bet365 refer-a-friend 最高 500 美元博彩奖金促销，
    #   金额被 gate 放行，博彩促销不是选品信号。只加 "bet365"。---
    r"|bet365"
    # --- 2026-12-24 补：第 161 次漏网（本轮 "peco"，首条新闻是
    #   Philadelphia Business Journal PECO 东北费城仓库被收购，
    #   电力公司地产新闻，不是选品信号。只加 "peco"。---
    r"|peco"
    # --- 2026-12-24 补：第 162 次漏网（本轮 "powerball numbers"，首条新闻是
    #   USA Today Powerball 中奖号码，彩票新闻，money/lottery 路径被 gate
    #   放行，不是选品信号。只加 "powerball"。---
    r"|powerball"
    # --- 2026-12-24 补：第 164 次漏网（本轮 "500000 scratch off sold
    #   before christmas"，首条新闻是 fox8 本地商店圣诞前售出 50 万美元
    #   刮刮乐彩票，金额被 gate 放行冲进热点第 8 名，彩票新闻不是选品
    #   信号。只加 "scratch off"；代价：scratch-off 地图/海报类商品
    #   热搜也会被拦，接受。---
    r"|scratch[-\s]off"
    # --- 2026-12-25 补：第 165/166 次漏网（本轮 "the view" 电视节目、
    #   "market close today" 股市收盘，均非选品信号）。---
    r"|the\s+view\b|market\s+close"
    # --- 2026-12-25 补：第 167 次漏网（本轮 "is stop and shop open on
    #   christmas"，首条新闻是 WWLP 西马萨诸塞零售商圣诞夜提前关门，
    #   门店营业时间新闻，同 #48/#54，不是选品信号。只加
    #   "open on christmas" 固定短语。---
    r"|open\s+on\s+christmas"
    # --- 2026-12-26 补：第 168 次漏网（本轮 "martin short"，首条新闻是
    #   Allrecipes 名人生吃西红柿的食谱/娱乐新闻，冲进热点第 4 名，
    #   不是选品信号。只加 "martin short" 人名短语。---
    r"|martin\s+short"
    # --- 2026-12-26 补：第 169 次漏网（本轮 "what time does walmart
    #   open today"，首条新闻是 Fast Company 圣诞节各零售商营业/关门
    #   时间汇总，门店营业时间新闻，同 #167，不是选品信号，冲进热点。
    #   只加 "what time does ... open" 与 "what's open and closed" 短语。---
    r"|what\s+time\s+does\s+\w+\s+open|what'?s\s+open\s+and\s+closed"
    # --- 2026-12-26 补：第 170 次漏网（本轮 "gutfeld!"，首条新闻是
    #   Yahoo Entertainment Greg Gutfeld 谈父亲的娱乐访谈，冲进热点
    #   第 3 名，不是选品信号。只加 "gutfeld"。---
    r"|gutfeld"
    # --- 2026-12-27 补：第 171 次漏网（本轮 "xrp ledger"，首条新闻是
    #   CryptoSlate 关于销毁 Ripple 持仓的加密货币新闻，不是选品
    #   信号。只加 "xrp ledger" 短语。---
    r"|xrp\s+ledger"
    # --- 2026-12-27 补：第 172 次漏网（本轮 "mandy moore"，首条新闻是
    #   People 明星女儿对时尚没兴趣的娱乐八卦，URL 里的 fashion 类目词
    #   把人名规则救回又通过 gate，冲进热点第 4 名，不是选品信号。
    #   只加 "mandy moore" 人名短语；代价：含该词的商品热搜也会被拦，接受。---
    r"|mandy\s+moore"
    # --- 2026-12-27 补：第 173 次漏网（本轮 "nvidia stocks"，首条新闻是
    #   Motley Fool 关于 3000 美元投资英伟达的股票投资预测，URL 里的
    #   usd3-000 金额通过 gate，不是选品信号。只加 "nvidia stocks" 短语；
    #   代价：含该词的商品热搜也会被拦，接受。---
    r"|nvidia\s+stocks"
    r"|spacex|starship|nasa|astronaut|astronauts|rocket\s+launch|space\s+launch|spacecraft|falcon\s+9|falcon\s+heavy|blue\s+origin|stock\s+sales?)\b",
    re.I)

# 2026-11-15 修复：否定词拦不住纯人名/地名/单字姓氏（mel gibson、
# michael j fox、serbia、lindstrom 等 15 条全部漏网，占据热点 60%）。
# 补三条只看标题的规则（新闻正文只用来救产品名）：
#   GTRENDS_NAME_RE：2–3 个单词的人名/片名类标题（如 Mel Gibson、
#     Michael J Fox、Dallas Love Field），且新闻里没有商业信号词 -> 否定；
#     新闻里有 price/launch/sale 等商业词时放行（Apple Watch Ultra、
#     Galaxy Z Fold 这类产品名靠新闻救回来）。Trends 标题常为小写，故 re.I。
#   GTRENDS_PLACE_RE：整个标题就是一个国家/地区名 -> 否定。
#   单词标题：新闻里没有商业信号词 -> 否定（lindstrom 这类单姓；
#     Labubu、Skims 这类单字产品名新闻里通常有 sold out/launch，不会误伤）。
#   GTRENDS_SHOPPING：购物节例外（Black Friday、Cyber Monday、Prime Day…），
#     不受人名规则影响。
GTRENDS_NAME_RE = re.compile(r"^[A-Z][a-z]+(?: [A-Z]\.?| [A-Z][a-z]+){1,2}$", re.I)
GTRENDS_PLACE_RE = re.compile(r"^(?:afghanistan|albania|algeria|argentina|armenia|australia|austria|azerbaijan|bangladesh|belarus|belgium|bolivia|bosnia|brazil|bulgaria|cambodia|canada|chile|china|colombia|croatia|cuba|cyprus|denmark|ecuador|egypt|estonia|ethiopia|finland|france|georgia|germany|ghana|greece|greenland|guatemala|haiti|honduras|hong kong|hungary|iceland|india|indonesia|iran|iraq|ireland|israel|italy|jamaica|japan|jordan|kazakhstan|kenya|kuwait|kyrgyzstan|latvia|lebanon|libya|lithuania|luxembourg|madagascar|malaysia|mali|malta|mexico|moldova|mongolia|morocco|myanmar|nepal|netherlands|nicaragua|niger|nigeria|norway|oman|pakistan|palestine|panama|paraguay|peru|philippines|poland|portugal|qatar|romania|russia|rwanda|senegal|serbia|singapore|slovakia|slovenia|somalia|south africa|south korea|spain|sri lanka|sudan|sweden|switzerland|syria|taiwan|tajikistan|tanzania|thailand|togo|tunisia|turkey|turkmenistan|uganda|ukraine|uruguay|uzbekistan|venezuela|vietnam|yemen|zambia|zimbabwe|gaza|kashmir|north korea|puerto rico)$", re.I)
# 2026-11-19 修复：$+数字规则原来写在 \b(?:...) 组里，\b 要求 $ 前是
# 词字符，于是 "costs $5" 这类真价格永远匹配不上，反而只有 "R$ 5,87"
# 这类货币符号报价能匹配（第 18 次漏网 dolar hoje 的根因）。现把
# $ 分支移出 \b 组，并加前置字母否定：独立 $+数字算价格信号，
# R$/US$/A$/C$ 等货币符号报价不算（A$AP Rocky 的旧修复仍成立）。
GTRENDS_COMMERCE_RE = re.compile(r"(?:(?<![A-Za-z])\$\s*\d|\b(?:price|prices|pricing|sale|sales|deal|deals|discount|discounts|coupon|coupons|launch|launches|launched|release|releases|released|preorder|pre-order|buy|buys|buying|shop|shopping|store|stores|restock|restocked|sold\s+out|review|reviews|unboxing|viral|goes\s+viral|craze|frenzy|tiktok|instagram|influencer|influencers|amazon|walmart|target|costco|shein|temu|ebay|etsy|shopify|brand|brands|product|products|gadget|gadgets|toy|toys|fashion|beauty|skincare|makeup|sneaker|sneakers|shoes|electronics|gaming|console|gift|gifts|haul|christmas|holiday\s+shopping|black\s+friday|cyber\s+monday|prime\s+day|singles\s+day|small\s+business\s+saturday)\b)", re.I)
GTRENDS_SHOPPING = {"black friday", "cyber monday", "prime day", "prime big deal days", "singles day", "small business saturday"}

# 2026-11-15 商业词门槛（gate，用户在 Trends 第 4 次漏网后拍板）：
# 否定词是"黑名单"，gate 是"白名单"——走到这一步还没被拦的条目，
# 只有标题/新闻/来源里带强商业词才放行。gate 词表故意比救援词表
# GTRENDS_COMMERCE_RE 严得多，后者只做人名规则的救援，本来就该宽松，
# 保持原样不动。
# 明确没放进 gate 的词：launch、release、review、viral、deal、price、
# 2026-11-15 第 5 次漏网："people magazine"（Rihanna 之子登封面娱乐新闻）
#   靠新闻标题里的 "A$AP Rocky" 漏进来——\$ 被当成价格信号，救回了人名规则
#   又通过了 gate。修复：\$ 只有后跟数字时才算价格信号（$99），"A$AP"
#   这类艺名拼写不再触发。
# pricing、amazon（裸词）、target（裸词）、brand、christmas、
# tiktok（裸词）、instagram、influencer、gaming——这些词会出现在
# 火箭/电影/游戏/政治/物价新闻里：GTA 6 靠 release、SpaceX 靠 launch
# 就是这么漏进来的。代价：Apple Watch Ultra / iPhone 17 Pro /
# Galaxy Z Fold 这类只有 price/release/review 的产品名会被拦，
# 它们本来也会经由其余 32 个源进来，接受这点损失。
# 2026-11-16 第 6 次漏网：\"adam devine\"（Adam Devine 谈“最差节日礼物”
# 娱乐新闻）靠新闻标题里的裸词 gift 救回人名规则又通过 gate。
# 修复：裸词 gift/gifts 移出 gate（GTRENDS_COMMERCE_RE 救援词表里保留，
# 人名规则仍可被救回，但最后的 gate 会拦住——deny-gate）。
# 但 gift guide / gift ideas / gift set / gift box / best gift 这类
# 明确的购物短语留在 gate 里，礼物指南类选品信号不至于全灭。
# 代价：新闻里只有裸词 gift 的纯礼物话题会被拦，接受这点损失，
# 礼物类选品信号仍可经其余 32 个源进来。
# 2026-11-17 第 9 次漏网："tara harding ford bronco purchase"（CBS：女子买下
# Ford Bronco、航班停飞后开车 27 小时回家的人情味新闻）靠新闻标题里的
# buys 通过 gate，冲进热点第 4 位。买/卖车的一次性个人消费故事不是选品
# 信号。修复：buy/buys/buying 移出 gate（GTRENDS_COMMERCE_RE 救援词表里
# 保留，人名规则仍可被救回，但最后的 gate 会拦住——deny-gate）。
# 代价：新闻里只有 buy/buys 的纯购买话题会被拦（如 "everyone is buying
# the Stanley Cup"），接受这点损失，购物类信号仍可经其余 32 个源进来；
# 真正的爆款通常还带 sale / sold out / restock / viral / tiktok shop 等
# 更强的词，不受影响。
# 2026-11-19 修复（同 GTRENDS_COMMERCE_RE）：$+数字原来在 \b 组里，
# 真价格 "costs $5" 匹配不上，只有 "R$ 5,87" 货币报价能过（第 18 次
# 漏网 dolar hoje 根因）。$ 分支移出 \b 组 + 前置字母否定。
GTRENDS_GATE_RE = re.compile(
    r"(?:(?<![A-Za-z])\$\s*\d|\b(?:sale|sales|discount|discounts|coupon|coupons|preorder|pre-order"
    r"|shop|shopping|store|stores|restock|restocked|sold\s+out"
    r"|unboxing|haul|walmart|costco|shein|temu|ebay|etsy|shopify|tiktok\s+shop"
    r"|sneaker|sneakers|gadget|gadgets|toy|toys|fashion|beauty|skincare|makeup"
    r"|shoe|shoes|electronics|console|product|products"
    r"|gift\s+ideas|gift\s+guide|gift\s+set|gift\s+box|best\s+gifts?"
    r"|holiday\s+shopping|black\s+friday|cyber\s+monday|prime\s+day"
    r"|prime\s+big\s+deal\s+days|singles\s+day|small\s+business\s+saturday"
    r"|in\s+stock|clearance|bestseller|best\s+seller)\b)",
    re.I)


def gtrends_verdict(title, news_title="", news_source=""):
    """一条 Trends 热搜的去留（供测试与 scrape_gtrends 共用）。
    返回 None 表示保留，否则返回命中的规则名。"""
    joined = " ".join([title, news_title, news_source])
    if GTRENDS_DENY.search(joined):
        return "deny-word"
    # 2026-11-27 补：第 55 次漏网（本轮 "sun"，首条新闻是 WMBF
    #   "FIRST ALERT: Cool and breezy Black Friday, plenty of sun this
    #   weekend"，天气预报，靠新闻标题里的 "black friday" 通过 gate。
    #   只拦标题本身就是单字天气词的情况："sun dress" / "sun hat" /
    #   "sun joe" 等多词商品标题不受影响；新闻标题里提 sun（如太阳能
    #   产品新闻）也不连累。）
    if title.strip().lower() in ("sun", "sunny"):
        return "deny-weather-word"
    # 2026-12-01 补：第 78 次漏网（本轮 "videos"，首条新闻是 ABC7
    #   "viral video shows ice agents dragging man…"，ICE 执法新闻，
    #   新闻标题里的 "viral"（病毒式传播视频）被当成商品信号，既救回
    #   了单字标题规则、又通过了 gate。通用词 video/videos 本身不是选品
    #   信号。只拦标题本身就是 video/videos 的情况（仿 sun 单字规则），
    #   新闻标题里提 video（如产品测评视频）不连累；gate 里的 viral 保
    #   留，真实病毒式传播商品热搜不受影响。---
    if title.strip().lower() in ("video", "videos"):
        return "deny-generic-word"
    # 2026-12-24 补：第 160 次漏网（本轮 "white"，首条新闻 BBC，
    # 单词颜色词靠新闻商业词通过 gate）。只拦标题本身就是 white，
    # "white shoes" 等多词商品标题不受影响。
    if title.strip().lower() in ("white",):
        return "deny-generic-word"
    # 2026-11-16 补：股票代码类热搜（第 8 次漏网："walmart stock"，Yahoo Finance
    #   沃尔玛 Q3 财报新闻，靠 gate 里的裸词 walmart 放行；第 7 次是
    #   "greg abel berkshire hathaway stock sales"，只拦了 stock sales。
    #   标题里出现独立单词 stock（如 walmart stock、tesla stock、stock market）
    #   是查股价/股市新闻，不是选品信号；"in stock / out of stock / low stock"
    #   是缺货信号，不拦；restock 不含独立 stock，不受影响。只看标题，不看
    #   新闻标题——新闻里提股价（如 Pop Mart stock）不应连累产品热搜。）
    if (re.search(r"\bstock\b", title, re.I)
            and not re.search(r"\b(?:in|out of|low)\s+stock\b", title, re.I)):
        return "deny-stock"
    # 西语动词 sale（"sale de …" = 离开）会误触英文商业词 sale 而放行
    # 人名/片名（如 La Mansión VIP），救援判断前先去掉 "sale de"。
    # "amazon music" 也去掉：音乐直播不是购物信号，否则
    # "Camp Flog Gnaw … Amazon Music Livestream" 会被 amazon 一词救回。
    joined_rescue = re.sub(r"\bsale\s+de\b", " ", joined, flags=re.I)
    joined_rescue = re.sub(r"\bamazon\s+music\b", " ", joined_rescue, flags=re.I)
    # 2026-11-15 补：标题含 lineup 且新闻无商业词 -> 否定（音乐节阵容类
    # 热搜，如 camp flog gnaw / coachella 阵容公布；产品线阵容如
    # "iPhone 17 lineup" 新闻里通常有 price/launch/release，会被救回）。
    if re.search(r"\blineup\b", title, re.I) and not GTRENDS_COMMERCE_RE.search(joined_rescue):
        return "deny-lineup"
    if (title.lower() not in GTRENDS_SHOPPING
            and GTRENDS_NAME_RE.match(title)
            and not GTRENDS_COMMERCE_RE.search(joined_rescue)):
        return "deny-name"
    if GTRENDS_PLACE_RE.match(title):
        return "deny-place"
    if len(title.split()) == 1 and not GTRENDS_COMMERCE_RE.search(joined_rescue):
        return "deny-single"
    # 2026-11-15 商业词门槛：上面都没拦住的条目，最后看有没有强商业词。
    # 购物节例外（GTRENDS_SHOPPING）不受此限。
    if (title.lower() not in GTRENDS_SHOPPING
            and not GTRENDS_GATE_RE.search(joined_rescue)):
        return "deny-gate"
    return None


def scrape_gtrends():
    """Google Trends 美国日榜 RSS，拉官方 RSS 后否定词过滤。

    为什么不在 sources.json 里直接挂 RSS：官方 RSS 所有条目共用同一个
    link（https://trends.google.com/trending/rss?geo=US），而 generate.py
    按链接去重，直接入库 10 条会塌成 1 条；且泛热搜（体育/名人/影视）
    占大多数，必须按源过滤——generate.py 没有按源过滤机制（noise 词是
    全局的，只扣分不排除）。所以在这里拉 RSS、过滤、重写成本地 feed：
    标题取热搜词，链接取首条新闻链接（每条唯一），时间取 pubDate。
    只有首条新闻链接缺失的条目才跳过。
    """
    raw = fetch("https://trends.google.com/trending/rss?geo=US")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    ns = {"ht": "https://trends.google.com/trending/rss"}
    raw_items = list(root.iter("item"))
    if not raw_items:
        # RSS 本身一条都没有：说明源结构变了或返回空壳，抛错走旧文件保护，
        # 不要把空文件写出去。
        raise RuntimeError("trends RSS has no items")
    out, seen = [], set()
    for el in raw_items:
        title = (el.findtext("title") or "").strip()
        if len(title) < 2:
            continue
        link = ""
        news_title = ""
        news_source = ""
        for ni in el.findall("ht:news_item", ns):
            u = ni.findtext("ht:news_item_url", namespaces=ns) or ""
            if u.strip():
                link = u.strip()
                news_title = ni.findtext("ht:news_item_title", namespaces=ns) or ""
                news_source = ni.findtext("ht:news_item_source", namespaces=ns) or ""
                break
        if not link or link in seen:
            continue
        if gtrends_verdict(title, news_title, news_source):
            continue
        pub = None
        pd = (el.findtext("pubDate") or "").strip()
        if pd:
            try:
                pub = datetime.strptime(pd, "%a, %d %b %Y %H:%M:%S %z").astimezone(CST)
            except ValueError:
                pub = None
        seen.add(link)
        out.append((title, link, pub))
    return out


SITES = [
    ("ebrun", "亿邦动力", "https://www.ebrun.com/", scrape_ebrun_fixed),
    ("cifnews", "雨果网", "https://www.cifnews.com/", scrape_cifnews),
    ("dsb", "电商报", "https://www.dsb.cn/", scrape_dsb),
    ("mjzj", "卖家之家", "https://www.mjzj.com/", scrape_mjzj),
    ("gtrends", "Google Trends 美国热搜", "https://trends.google.com/trending/rss?geo=US", scrape_gtrends),
    ("nichehunter", "NicheHunter TikTok 热销", "https://nichehunter.com/tools/winning-product-finder/", scrape_nichehunter),
    ("jadeship", "JadeShip 1688 七日榜", "https://www.jadeship.com/feed/top/7-days/1688", scrape_jadeship),
    ("sellersprite", "卖家精灵博客", "https://www.sellersprite.com/cn/blog/", scrape_sellersprite),
    ("sellthetrend", "Sell The Trend 爆款榜", "https://www.sellthetrend.com/blog/winning-products", scrape_sellthetrend),
    ("tokconnect-rising", "TokConnect TikTok Shop 涨幅榜", "https://tokconnect.com/trends/tiktok-shop/rising-products/", scrape_tokconnect_rising),
    ("tokconnect-breakout", "TokConnect TikTok Shop 新品爆发榜", "https://tokconnect.com/trends/tiktok-shop/breakout-products/", scrape_tokconnect_breakout),
    ("tokconnect-search", "TokConnect TikTok 搜索榜", "https://tokconnect.com/trends/products/", scrape_tokconnect_search),
    ("chanmama-yyq", "蝉妈妈抖音销量周榜", "https://www.chanmama.com/yunyingquan/", scrape_chanmama),
]

# 本轮抓到少于多少条时保留旧文件（默认 3；gtrends 是日榜快照，
# 过滤后剩 0-2 条是正常情况（美国日榜常被体育/名人占满），0 条也写文件，
# 表示“今天没有产品类热搜”，不让旧榜单多留一天；只有拉取本身失败时才保旧文件）。
MIN_KEEP = {"gtrends": 0}


def main():
    os.makedirs(FEED_DIR, exist_ok=True)
    results = {}
    for sid, name, link, fn in SITES:
        try:
            items = fn()
        except Exception as e:
            print(f"{sid}: ERR {e}", flush=True)
            results[sid] = 0
            continue
        need = MIN_KEEP.get(sid, 3)
        if len(items) < need:
            print(f"{sid}: only {len(items)} items, keeping old file", flush=True)
            results[sid] = len(items)
            continue
        write_rss(os.path.join(FEED_DIR, sid + ".xml"), name, link, items)
        print(f"{sid}: {len(items)} items -> data/feeds/{sid}.xml", flush=True)
        results[sid] = len(items)
        time.sleep(2)
    print("done:", results)
    return 0 if all(v >= MIN_KEEP.get(k, 3) for k, v in results.items()) else 1


if __name__ == "__main__":
    sys.exit(main())
