"""Temporary: how fast the free Thai model runs on this runner in each number format. Made-up sentences only."""
import gc, os, sys, time, torch
sys.path.insert(0, 'scanner')
from transformers import AutoModelForCausalLM, AutoTokenizer
T = ['Northfield Robotics raised its full-year revenue forecast to $2.4 billion after third-quarter sales grew 18%, helped by strong demand from warehouse customers.',
     'Shares of Harbor Biotech fell 12% after the company said a late-stage trial of its lead drug missed its main goal.',
     'Copperline Energy will cut 300 jobs and close two plants by March 2027 as it tries to reduce costs by $45 million a year.',
     'The board approved a quarterly dividend of $0.35 per share, payable on January 15 to shareholders of record on January 2.',
     'Lakeview Software signed a five-year cloud agreement worth $120 million with a large European bank.',
     'Strong order growth and higher margins support the outlook, although the company faces rising competition.',
     'Pinecrest Foods recalls 40,000 cases of frozen meals over a labeling error.', 'Granite Semiconductor beats estimates as AI chip sales double.']
f = open('/proc/cpuinfo').read()
print('CPU', [l for l in f.split('\n') if 'model name' in l][0], {k: k in f for k in ('avx2', 'avx512f', 'avx512_vnni', 'avx512_bf16', 'amx_bf16', 'amx_int8')}, os.cpu_count(), torch.__version__, flush=True)
torch.set_num_threads(os.cpu_count())
M = 'iapp/ChindaMT-2B'
tk = AutoTokenizer.from_pretrained(M, padding_side='left')
ps = [tk.apply_chat_template([{'role': 'user', 'content': 'Translate English to Thai.\n\nEN: ' + t}], tokenize=False, add_generation_prompt=True, enable_thinking=False) for t in T]
x = tk(ps, return_tensors='pt', padding=True)
def go(name, mo):
    with torch.inference_mode():
        t = time.time(); mo.generate(**x, max_new_tokens=2, do_sample=False); a = time.time() - t
        print(name, f'first words {a:.1f} s', flush=True)
        if a > 60: return
        t = time.time(); g = mo.generate(**x, max_new_tokens=120, do_sample=False, repetition_penalty=1.05)
    n = g.shape[1] - x['input_ids'].shape[1]
    print(name, f'{n} steps in {time.time()-t:.1f} s', flush=True)
    for s in tk.batch_decode(g[:, x['input_ids'].shape[1]:], skip_special_tokens=True): print('   ', s, flush=True)
from torch.ao.nn.quantized.dynamic import Linear as QL
mo = AutoModelForCausalLM.from_pretrained(M, dtype=torch.float32, use_safetensors=True).eval()
n = 0
for m in list(mo.modules()):
    for k, c in list(m.named_children()):
        if type(c) is torch.nn.Linear and k != 'lm_head':
            c.qconfig = torch.ao.quantization.default_dynamic_qconfig if '--channel' not in sys.argv else torch.ao.quantization.per_channel_dynamic_qconfig
            setattr(m, k, QL.from_float(c)); del c; n += 1
gc.collect()
print('quantized', n, flush=True)
go('int8', mo)
