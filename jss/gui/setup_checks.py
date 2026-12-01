"""Local preflight shared by the setup guide and run endpoint."""
import importlib.util
import os
import sys
from pathlib import Path
from urllib.parse import urlparse
import requests
from ..asr import find_crispasr
from ..config import PROVIDER_PRESETS, provider_config
from ..proc import find_tool, probe, SUB_EXTS

KEYS = {'deepseek':'DEEPSEEK_API_KEY','deepl':'DEEPL_API_KEY','openai':'OPENAI_API_KEY',
        'anthropic':'ANTHROPIC_API_KEY','gemini':'GEMINI_API_KEY','openrouter':'OPENROUTER_API_KEY',
        'custom':'CUSTOM_API_KEY'}

def set_session_key(provider, value):
    if provider not in KEYS or not isinstance(value,str) or not value.isascii() or not 1 <= len(value.strip()) <= 1024 or any(ord(c)<33 or ord(c)>126 for c in value.strip()):
        raise ValueError('Choose a listed provider and enter one non-empty key without spaces.')
    os.environ[KEYS[provider]] = value.strip()

def checklist(s, *, require_source=True, media=True):
    rows=[]
    def check(label, ok, fix):
        rows.append({'label':label,'ok':bool(ok),'detail': 'Ready' if ok else fix})
    check('Python and HTTP library',sys.version_info >= (3,10),'Install Python 3.10+ and launch with Start.cmd.')
    src=Path(s.source).expanduser() if s.source else None
    if require_source:
        check('Source file',src and src.is_file(),'Browse to an existing Japanese recording or subtitle file.')
    media = src.suffix.lower() not in SUB_EXTS if src else media
    steps=set(s.steps or ('audio','asr','mt','rewrite','postedit','vision','qc','export'))
    # Chinese needs a Mandarin-capable model; Kotoba-Whisper is Japanese only.
    if media and 'asr' in steps and s.mode.endswith('_zh') and 'kotoba' in (s.asr_model or '').lower():
        check('Chinese-capable speech model', False, 'Pick “Whisper large-v3 (Chinese)” or a CrispASR Mandarin model for Chinese modes.')
    if media:
        ff=bool(find_tool('ffmpeg') and find_tool('ffprobe'))
        check('FFmpeg + ffprobe',ff,'Install FFmpeg, add its bin folder to PATH, and reopen Start.cmd.')
        if ff and src and src.is_file() and require_source:
            try: has_audio=probe(src)['has_audio']
            except Exception: has_audio=False
            check('Readable audio stream',has_audio,'Choose a recording with a playable Japanese audio track.')
        if 'asr' in steps:
            fw=s.asr_engine=='faster-whisper'
            label = 'Chinese speech recogniser' if s.mode.endswith('_zh') else 'Japanese speech recogniser'
            check(label,bool(importlib.util.find_spec('faster_whisper')) if fw else s.asr_engine=='crispasr' and find_crispasr(),'Install the selected recogniser, or import a subtitle file instead.')
    if 'mt' in steps and s.mt_provider=='deepl': check('DeepL key (present)',os.getenv(KEYS['deepl']),'Add a DeepL API key in Start Here or skip the optional draft.')
    need_llm='rewrite' in steps or ('mt' in steps and s.mt_provider=='llm')
    if need_llm and s.llm_provider not in ('ollama','lmstudio'):
        cfg=provider_config(s); local=urlparse(cfg['base_url']).hostname in {'localhost','127.0.0.1','::1'}
        check('Translation endpoint and model',cfg['base_url'] and cfg['model'],'Select a provider and model; custom servers need an explicit base URL.')
        check('Translation key (presence only)',local or cfg['api_key'],f'Add your {s.llm_provider} API key in Start Here.')
    needed=[]
    if need_llm and s.llm_provider=='ollama': needed.append(provider_config(s)['model'])
    if need_llm and s.llm_provider=='lmstudio':
        url = provider_config(s)['base_url'].rstrip('/')
        try:
            requests.get(url + '/models', timeout=3).raise_for_status()
            reachable = True
        except requests.RequestException:
            reachable = False
        check('LM Studio server', reachable, 'Start LM Studio, load a model, and enable its local server.')
    if media and 'vision' in steps and s.vision_provider=='ollama': needed.append(s.vision_model)
    if needed:
        try:
            from ..vision import _ollama_host
            response=requests.get(_ollama_host()+'/api/tags',timeout=3);response.raise_for_status();tags={m['name'] for m in response.json()['models']}
        except (requests.RequestException,KeyError,ValueError,TypeError): tags=set()
        for model in needed: check('Ollama: '+model,model in tags or model+':latest' in tags,'Start Ollama and run: ollama pull '+model)
    for path in s.glossary_files: check('Custom dictionary: '+Path(path).name,Path(path).is_file() and Path(path).suffix.lower()=='.csv','Choose an existing UTF-8 CSV or remove its path.')
    return {'ok':all(r['ok'] for r in rows),'checks':rows}
