"""Subject-specific sources. Query one representative phrase per specialty."""
from functools import lru_cache
import re
from urllib.parse import urljoin
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup, SoupStrainer
import requests

from . import paper_sources

_RULES = {
    'vision': r'计算机视觉|图像|视频|时[间序]动作|目标检测|computer vision|image (?:recognition|segmentation|classification)|object detection|video|temporal action',
    'nlp': r'自然语言|语言模型|机器翻译|文本分类|信息抽取|问答系统|\bnlp\b|language model|machine translation|natural language|text classification|question answering',
    'cs': r'计算机|机器学习|深度学习|神经网络|人工智能|数据库|软件工程|machine learning|deep learning|neural network|artificial intelligence|computer science|software engineering|graph learning|transformer',
    'medicine': r'医学|临床|治疗|诊断|癌|肿瘤|疾病|患者|糖尿病|心血管|clinical|medical|therapy|cancer|tumou?r|disease|patient|diabetes|diagnos|cardiovascular',
    'biology': r'生物|蛋白|基因|细胞|生态|植物|遗传|biolog|protein|genom|\bgene\b|cellular|\bcells?\b|ecolog|genetic|botany',
}


def disciplines(topic, plan):
    text = ' '.join([topic, plan['query'], plan['scope']])
    fields = {name for name, pattern in _RULES.items() if re.search(pattern, text, re.I)}
    fields.update(name for name in plan.get('disciplines', []) if name in _RULES)
    if fields & {'vision', 'nlp'}:
        fields.add('cs')
    return sorted(fields)


def _record(source, url, title, year, venue, authors, abstract='', doi='', pdf='', kind='journal'):
    return dict(id=url, sourceUrl=url, title=title, year=year, venue=venue or '来源未标注',
                venueYear=year, venueType=kind, authors=authors, abstract=abstract, doi=doi,
                abstractSourceUrl=url if abstract else '', openAccessUrl=pdf,
                sources=[source], topics=[], citedByCount=0, date='')


def _get(session, url, **params):
    response = session.get(url, params=params, headers=paper_sources.HEADERS, timeout=9)
    response.raise_for_status()
    return response


def europe_pmc(query, first, last, session):
    phrase = query.replace('"', ' ')
    response = _get(session, 'https://www.ebi.ac.uk/europepmc/webservices/rest/search',
                    query=f'TITLE_ABS:"{phrase}" AND PUB_YEAR:[{first} TO {last}] AND (SRC:MED OR SRC:PMC OR SRC:PPR)',
                    format='json', resultType='core', pageSize=50)
    papers = []
    for row in response.json().get('resultList', {}).get('result', []):
        year = str(row.get('pubYear'))
        if not year.isdigit() or not row.get('title') or not row.get('id') or not row.get('source'):
            continue
        url = f"https://europepmc.org/article/{row['source']}/{row['id']}"
        authors = [a['fullName'] for a in (row.get('authorList') or {}).get('author', []) if a.get('fullName')]
        abstract = BeautifulSoup(row.get('abstractText') or '', 'html.parser').get_text(' ', strip=True)
        pdf = next((v['url'] for v in (row.get('fullTextUrlList') or {}).get('fullTextUrl', [])
                    if v.get('documentStyle') == 'pdf' and v.get('availabilityCode') == 'OA' and v.get('url')), '')
        papers.append(_record('Europe PMC', url, row['title'], int(year), row.get('journalTitle'),
                              authors, abstract, row.get('doi') or '', pdf))
    return papers


def pubmed(query, first, last, session):
    base = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/'
    ids = _get(session, base+'esearch.fcgi', db='pubmed', term=query, retmode='json',
               mindate=first, maxdate=last, datetype='pdat', retmax=50, sort='relevance'
               ).json()['esearchresult']['idlist']
    if not ids:
        return []
    xml = _get(session, base+'efetch.fcgi', db='pubmed', id=','.join(ids), retmode='xml')
    papers = []
    for item in ET.fromstring(xml.content).findall('PubmedArticle'):
        article = item.find('MedlineCitation/Article')
        pmid = item.findtext('MedlineCitation/PMID')
        if article is None or not pmid or article.find('ArticleTitle') is None:
            continue
        date = article.find('Journal/JournalIssue/PubDate')
        year = (date.findtext('Year') or date.findtext('MedlineDate') or '')[:4] if date is not None else ''
        if not year.isdigit():
            continue
        title = ''.join(article.find('ArticleTitle').itertext())
        abstract = ' '.join(''.join(p.itertext()) for p in article.findall('Abstract/AbstractText'))
        authors = [' '.join(filter(None, [a.findtext('ForeName'), a.findtext('LastName')]))
                   for a in article.findall('AuthorList/Author')]
        doi = item.findtext("PubmedData/ArticleIdList/ArticleId[@IdType='doi']") or ''
        papers.append(_record('PubMed', f'https://pubmed.ncbi.nlm.nih.gov/{pmid}/', title, int(year),
                              article.findtext('Journal/Title'), authors, abstract, doi))
    return papers


def acl(query, first, last, session):
    # ACL registers its proceedings under the 10.18653 prefix.
    response = _get(session, 'https://api.crossref.org/prefixes/10.18653/works',
                    **{'query.title': query, 'rows': 50,
                       'filter': paper_sources.crossref_filters(first, last)})
    papers = []
    for row in response.json()['message']['items']:
        match = re.fullmatch(r'10\.18653/v1/([\w.-]+)', row.get('DOI', ''), re.I)
        if not match:
            continue
        for paper in paper_sources._crossref_papers([row]):
            url = 'https://aclanthology.org/' + match[1]
            paper.update(sourceUrl=url+'/', publisherUrl=url+'/', openAccessUrl=url+'.pdf', sources=['ACL Anthology', 'Crossref'])
            papers.append(paper)
    return papers


@lru_cache(maxsize=12)
def _cvf_index(event, session, day):
    url = 'https://openaccess.thecvf.com/' + event
    response = _get(session, url, day='all')
    soup = BeautifulSoup(response.content, 'html.parser', parse_only=SoupStrainer('dt'))
    entries = []
    for link in soup.select('dt.ptitle a[href]'):
        page = urljoin(url, link['href'])
        if page.startswith('https://openaccess.thecvf.com/') and '/html/' in page and page.endswith('.html'):
            entries.append((link.get_text(' ', strip=True), page))
    return entries


def cvf(query, first, last, session):
    from datetime import date
    # Bound cold-start downloads.
    terms = [t for t in query.split('|') if t]
    papers = []
    last_error = None
    loaded = False
    for year in range(last, max(first-1, last-2), -1):
        for venue in (('CVPR', 'ICCV') if year % 2 else ('CVPR',)):
            try:
                entries = _cvf_index(venue + str(year), session, date.today())
            except (requests.RequestException, AttributeError, KeyError, TypeError) as exc:
                last_error = exc
                continue
            loaded = True
            for title, page in entries:
                if any(term.casefold() in title.casefold() for term in terms):
                    paper = _record('CVF', page, title, year, venue, [],
                                    pdf=page.replace('/html/', '/papers/')[:-5]+'.pdf', kind='conference')
                    paper['publisherUrl'] = page
                    papers.append(paper)
    if not loaded and last_error:
        raise last_error
    return papers
