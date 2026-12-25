"""Regression check: PDF tables show a bilingual caption, never raw table markup."""
from pathlib import Path
import unittest

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]


class ReaderTableTest(unittest.TestCase):
    def test_guided_source_expands_exact_quote_and_links_pdf_page(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
            try:
                page = browser.new_page()
                page.set_content('<div id="reader"></div>')
                page.add_script_tag(path=str(ROOT / 'frontend' / '02_literature_analysis/02_02_paper_analysis/paper-reader.js'))
                page.evaluate("""() => window.renderPaperReaders(document.querySelector('#reader'), {
                  documents:[{title:'Sample',localPdfUrl:'/api/uploads/sample.pdf',organizedAnalysis:{
                    model:'test',evidenceTruncated:true,sections:[{id:'problem',title:'研究问题',text:'概括',
                      guidedPoints:[{heading:'候选方法解决什么？',observation:'指向数据。',
                        interpretation:'在该设置下有效。',nextCheck:'核对分组结果。',
                        references:[{id:'p3b0',page:3,type:'text',
                          before:'Before ',quote:'<img src=x> original',after:' after.'}]}]}]}}]}, x=>x)""")
                button = page.get_by_role('button', name='查看证据 1，第 3 页原句')
                button.click()
                self.assertEqual(page.locator('.reader-guided-source mark').inner_text(), '<img src=x> original')
                self.assertEqual(page.locator('.reader-guided-source img').count(), 0)
                self.assertEqual(page.get_by_role('link', name='打开 PDF 原页').get_attribute('href'),
                                 '/api/uploads/sample.pdf#page=3')
                page.get_by_role('button', name='收起原文').click()
                self.assertEqual(button.get_attribute('aria-expanded'), 'false')
                self.assertFalse(page.locator('.reader-guided-source').is_visible())
            finally:
                browser.close()

    def test_subtable_uses_reviewed_translation_and_never_translates_partial_source(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
            try:
                page = browser.new_page()
                page.set_content('<div id="reader"></div>')
                page.add_script_tag(path=str(ROOT / 'frontend' / '02_literature_analysis/02_02_paper_analysis/paper-reader.js'))
                page.evaluate("""() => {
                  const source='(a) Spatial video resolution analysis. The backbone is Swin-T with the first 2 stages frozen.';
                  const base={type:'table',page:3,groupId:'g',groupCaption:'Table 1. Experiments',captionZh:'表 1：实验',text:'| X | Y |\\n|---|---|\\n| 1 | 2 |'};
                  const items=[{...base,id:'a',groupOrder:1,subCaption:source,subCaptionZh:'(a) 空间视频分辨率分析。骨干网络采用 Swin-T，前 2 个阶段被冻结。'},
                    {...base,id:'b',groupOrder:2,subCaption:'(b) The backbone is frozen.'}];
                  window.renderPaperReaders(document.querySelector('#reader'),{documents:[{title:'Sample',organizedAnalysis:{model:'test',sections:[{id:'experiment',title:'实验结果与结论',text:'分析',media:items}]}}]},x=>x);
                }""")
                self.assertIn('前 2 个阶段被冻结', page.locator('.reader-subcaption').first.inner_text())
                self.assertEqual(page.locator('.reader-subcaption').last.inner_text(), '(b) The backbone is frozen.')
                self.assertEqual(page.locator('.reader-subcaption[data-translate-source]').count(), 0)
            finally:
                browser.close()

    def test_image_table_omits_extracted_html(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
            try:
                page = browser.new_page()
                page.set_content('<div id="reader"></div>')
                page.add_script_tag(path=str(ROOT / 'frontend' / '02_literature_analysis/02_02_paper_analysis/paper-reader.js'))
                page.evaluate("""() => {
                  const caption = 'Table 2: Comparing models on THUMOS14.';
                  window.renderPaperReaders(document.querySelector('#reader'), {documents:[{
                    title:'Sample', localPdfUrl:'/api/uploads/sample.pdf', organizedAnalysis:{model:'test', sections:[{
                      id:'problem', title:'研究问题', text:'分析',
                      media:[{id:'t1',type:'table',page:10,url:'/api/parsed/test/table.png',caption,
                        text:'<table><tbody><tr><td>RAW_TABLE_HTML</td></tr></tbody></table>'}],
                      evidence:[{id:'t1',type:'table',page:10,caption,
                        text:'<table><td>RAW_TABLE_HTML</td></table>'}]
                    }]}
                  }]}, x=>x);
                }""")
                self.assertEqual(page.locator('.reader-media img').count(), 1)
                self.assertIn('Table 2:', page.locator('.reader-media figcaption').inner_text())
                self.assertEqual(page.locator('.reader-media [data-translate-source]').count(), 0)
                self.assertNotIn('RAW_TABLE_HTML', page.locator('#reader').inner_text())
                self.assertEqual(page.locator('.reader-evidence').count(), 0)
            finally:
                browser.close()

    def test_internal_review_issues_never_appear_in_reader(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe')
            try:
                page = browser.new_page()
                page.set_content('<div id="reader"></div>')
                page.add_script_tag(path=str(ROOT / 'frontend' / '02_literature_analysis/02_02_paper_analysis/paper-reader.js'))
                page.evaluate("""() => {
                  const media={id:'f1',type:'image',page:4,caption:'Fig. 1. Temporal action detection.',
                    captionZh:'图 1：电力动车组。',captionReview:{status:'needs_review',
                      issues:['草稿翻译完全错误，已依据原文重新翻译']}};
                  window.renderPaperReaders(document.querySelector('#reader'), {documents:[{
                    title:'Sample',organizedAnalysis:{model:'test',sections:[{id:'method',title:'方法路线',
                      text:'分析',media:[media]}]}}]}, x=>x);
                }""")
                text = page.locator('#reader').inner_text()
                self.assertIn('Fig. 1. Temporal action detection.', text)
                self.assertNotIn('电力动车组', text)
                self.assertNotIn('草稿翻译', text)
                self.assertNotIn('标注待核对', text)
            finally:
                browser.close()


if __name__ == '__main__':
    unittest.main()
