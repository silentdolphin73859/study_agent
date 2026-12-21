"""超星/泛雅课程平台（如 smartcourse）适配器占位。

平台自带「课表」板块，数据与教务系统同步，但不同学校页面/接口差异较大，
因此先做「识别 + 明确降级指引」，不作为默认抓取路径：

* 首选：直接使用学校教务系统适配器（hust_hub / zfsoft_* / qiangzhi）
* 备选：在平台课表页打开 DevTools，复制一条课表数据请求的 cURL/HAR 后，
  用 ``timetable fetch --adapter generic-har``（规划中）或导出文件后用
  ``timetable import`` 导入
"""
from __future__ import annotations

from ..errors import NotImplementedVendor


class SmartcourseAdapter:
    name = "smartcourse"
    vendor = "smartcourse"
    experimental = True
    description_text = "超星/泛雅课程平台课表板块（未内置，建议走教务系统适配器）"

    def fetch(self, http, session, school, term):
        raise NotImplementedVendor(
            "超星/泛雅课程平台的课表接口尚未内置",
            detail=(
                "建议走教务系统适配器（hust_hub / zfsoft_new / zfsoft_old / qiangzhi）；"
                "或在课表页 F12 → Network 导出 HAR，用 'timetable extract --har xxx.har' 自动提取；"
                "也可把课表接口返回的 JSON 保存后 'timetable import --input xxx.json --format raw'。"
            ),
        )
