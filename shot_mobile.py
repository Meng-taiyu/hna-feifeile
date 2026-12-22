# 手机视口截图：看移动端布局哪里乱了
import asyncio, sys
from playwright.async_api import async_playwright

URL = "file:///home/mengtaiyu1023/hna-feifeile/web/index.html"

async def main():
    async with async_playwright() as pw:
        try:
            browser = await pw.chromium.launch()
        except Exception:
            import glob
            exe = glob.glob("/home/mengtaiyu1023/.cache/ms-playwright/chromium-*/chrome-linux*/chrome")[0]
            browser = await pw.chromium.launch(executable_path=exe)
        page = await browser.new_page(
            viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        await page.goto(URL)
        await page.wait_for_timeout(4500)  # 等 boot 解压 + intro
        await page.screenshot(path="/tmp/m1_boot.png")
        # 打开抽屉（点 ☰）
        await page.click("#collapse")
        await page.wait_for_timeout(600)
        await page.screenshot(path="/tmp/m2_drawer.png")
        # 输入出发/到达触发结果
        await page.fill("#from", "广东")
        await page.press("#from", "Enter")
        await page.fill("#to", "云南")
        await page.press("#to", "Enter")
        await page.wait_for_timeout(1200)
        await page.screenshot(path="/tmp/m3_result.png")
        # 竖屏小屏（iPhone SE 320px 宽）
        await page.set_viewport_size({"width": 320, "height": 568})
        await page.wait_for_timeout(800)
        await page.screenshot(path="/tmp/m4_320.png")
        print("JS errors:", errs or "none")
        await browser.close()

asyncio.run(main())
