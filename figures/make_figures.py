# Figures of the article: SVG plus a 300 dpi PNG fallback in figures/out/.
#   python3 figures/make_figures.py        (needs numpy and matplotlib)
# EP_RES: folder with tests/results/*.json ; EP_FIGS: output folder.
import json, math, os, csv
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) if '__file__' in globals() else '.'
RES = os.environ.get('EP_RES', os.path.join(_ROOT, 'tests', 'results'))
OUTF = os.environ.get('EP_FIGS', os.path.join(_ROOT, 'figures', 'out'))
if 'apply_figure_style' not in globals():          # plain matplotlib when run as a script
    def apply_figure_style(sizes=(9, 8, 7)):
        plt.rcParams.update({'font.size': sizes[0], 'axes.labelsize': sizes[0], 'axes.titlesize': sizes[0],
                             'legend.fontsize': sizes[1], 'xtick.labelsize': sizes[2], 'ytick.labelsize': sizes[2],
                             'axes.spines.top': False, 'axes.spines.right': False, 'legend.frameon': False,
                             'savefig.bbox': 'tight', 'savefig.dpi': 300})
    render_check = lambda *a, **k: {}
    def panel_letter(ax, letter, dx=-0.18, dy=1.02, **k):
        ax.text(dx, dy, letter, transform=ax.transAxes, fontweight='bold', va='bottom', ha='left')
os.makedirs(OUTF, exist_ok=True)
J = lambda n: json.load(open(os.path.join(RES, n)))

W = 6.3            # text width of the manuscript (A4, 2.5 cm margins), inches
apply_figure_style(sizes=(9, 8, 7))
plt.rcParams['svg.fonttype'] = 'none'                     # text stays text in the SVG
plt.rcParams['font.family'] = ['Liberation Sans', 'DejaVu Sans']
import logging; logging.getLogger('matplotlib.font_manager').setLevel(logging.ERROR)

# Okabe-Ito based, colour-vision safe; one colour per evaluation strategy everywhere
C = {'native': '#000000', 'precompiled': '#0072B2', 'arrays': '#009E73', 'immutable': '#56B4E9',
     'per_formula': '#CC79A7', 'per_row': '#D55E00', 'dynamic': '#E69F00', 'application': '#7F7F7F', 'jsonb': '#999999'}
INK, GREY, LIGHT = '#1A1A1A', '#6B6B6B', '#F2F2F2'
BLUE_FILL, GREEN_FILL, ORANGE_FILL = '#E3EEF8', '#E2F3EC', '#FBEBDD'
checks = {}

def save(fig, name, final_w=W):
    svg = os.path.join(OUTF, name + '.svg')
    fig.savefig(svg)
    t = open(svg, encoding='utf-8').read()          # font fallbacks for Word and browsers
    t = t.replace("'Liberation Sans'", "Arial, 'Liberation Sans', Helvetica, sans-serif").replace("'DejaVu Sans Mono'", "Consolas, 'DejaVu Sans Mono', monospace")
    t = t.replace("'DejaVu Sans'", "Arial, 'DejaVu Sans', sans-serif")
    open(svg, 'w', encoding='utf-8').write(t)
    png = os.path.join(OUTF, name + '.png')                 # fallback picture for Word and the checks
    fig.savefig(png, dpi=300)
    found = render_check(fig, final_width_in=final_w, min_pt=7)
    checks[name] = {k: v for k, v in found.items() if v}
    plt.close(fig)

# ----------------------------------------------------------------- schematics
def box(ax, x, y, w, h, text, fc, ec, fs=8, bold=False, tc=INK):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle='round,pad=0,rounding_size=0.012',
                                fc=fc, ec=ec, lw=1.0, mutation_aspect=1))
    ax.text(x + w / 2, y + h / 2, text, ha='center', va='center', fontsize=fs, color=tc,
            weight='bold' if bold else 'normal', linespacing=1.25)
    return (x, y, w, h)

def arrow(ax, p, q, color=GREY, ls='-', lw=1.0):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle='-|>', mutation_scale=9, color=color, lw=lw,
                                 linestyle=ls, shrinkA=0, shrinkB=0))

def right(b):  return (b[0] + b[2], b[1] + b[3] / 2)
def left(b):   return (b[0], b[1] + b[3] / 2)
def top(b):    return (b[0] + b[2] / 2, b[1] + b[3])
def bottom(b): return (b[0] + b[2] / 2, b[1])

def canvas(h):
    fig = plt.figure(figsize=(W, h))
    ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, 1); ax.set_ylim(0, h / W); ax.axis('off')
    return fig, ax

# Fig. 1 architecture: three rows, no crossing connectors
fig, ax = canvas(3.1); H = 3.1 / W
ax.text(0.0, H - 0.005, 'Compile time: IMMUTABLE functions, once per formula', fontsize=9, weight='bold', va='top', color=INK)
n, gap, bh = 5, 0.04, 0.095
bw = (0.995 - (n - 1) * gap) / n
y1 = H - 0.17
labels = ['expression\ntext', 'ep_tokenize\n(regular\nexpression)', 'ep_compile\n(shunting-yard,\nsyntax, arity)',
          'ep_fold\n(constant folding,\nlazy if)', 'ep_instr[ ]\n(postfix code)']
fills = [(LIGHT, '#BDBDBD')] + [(BLUE_FILL, C['precompiled'])] * 3 + [(ORANGE_FILL, C['per_row'])]
tb = []
for i_ in range(n):
    b = box(ax, i_ * (bw + gap), y1, bw, bh, labels[i_], *fills[i_], fs=7.5)
    if i_: arrow(ax, right(tb[-1]), left(b))
    tb.append(b)
for i_, t in enumerate(['tokens', 'postfix code', 'folded code']):
    xm = (right(tb[i_ + 1])[0] + left(tb[i_ + 2])[0]) / 2
    ax.text(xm, y1 + bh + 0.008, t, ha='center', va='bottom', fontsize=7, color=GREY)
# optional storage directly below the code
y_g = 0.205
gc = box(ax, tb[4][0], y_g, bw, 0.065, 'stored in a\ngenerated column', ORANGE_FILL, C['per_row'], fs=7.5)
arrow(ax, bottom(tb[4]), top(gc), color=C['per_row'])
ax.text(0.0, 0.192, 'Run time: once per row', fontsize=9, weight='bold', va='top', color=INK)
# run-time row
y2, bh2 = 0.02, 0.11
r1 = box(ax, 0.0, y2, bw, bh2, 'rows of one or\nmore tables', LIGHT, '#BDBDBD', fs=7.5)
r2 = box(ax, bw + gap, y2, bw, bh2, 'variables:\njsonb object, or\nnames[ ], vals[ ]', LIGHT, '#BDBDBD', fs=7.5)
r3 = box(ax, 2 * (bw + gap), y2, 2 * bw + gap, bh2, 'evalparser_run\n(stack machine)', GREEN_FILL, C['arrays'], fs=8, bold=True)
r4 = box(ax, 4 * (bw + gap), y2, bw, bh2, 'float8 value\nor SQL NULL', LIGHT, '#BDBDBD', fs=7.5)
arrow(ax, right(r1), left(r2)); arrow(ax, right(r2), left(r3)); arrow(ax, right(r3), left(r4))
# code enters the run box from above: elbow from the stored column
xe = r3[0] + r3[2] * 0.62
ax.plot([gc[0], xe], [gc[1] + gc[3] / 2] * 2, color=C['per_row'], lw=1.0)
arrow(ax, (xe, gc[1] + gc[3] / 2), (xe, r3[1] + r3[3]), color=C['per_row'])
ax.text(xe + 0.008, (gc[1] + gc[3] / 2 + r3[1] + r3[3]) / 2, 'code', fontsize=7, color=GREY, va='center')
save(fig, 'fig01_architecture')

# Fig. 6 data flow of the multi-table example
fig, ax = canvas(2.5); H = 2.5 / W
cw, ch = 0.19, 0.085
yA, yB, yC = H - 0.095, H - 0.215, 0.015
t1 = box(ax, 0.0, yA, cw, ch, 'beams\n(p, l, b, h)', BLUE_FILL, C['precompiled'], fs=7.5)
t2 = box(ax, 0.0, yB, cw, ch, 'materials\n(e, fy)', BLUE_FILL, C['precompiled'], fs=7.5)
t3 = box(ax, 0.0, yC, cw, ch, 'formulas\n(expression)', ORANGE_FILL, C['per_row'], fs=7.5)
j_ = box(ax, 0.27, (yA + yB) / 2, 0.24, ch, 'JOIN, then\nto_jsonb(v) || to_jsonb(m)', LIGHT, '#BDBDBD', fs=7.5)
cp = box(ax, 0.27, yC, 0.24, ch, 'evalparser_compile\n(generated column)', ORANGE_FILL, C['per_row'], fs=7.5)
ym = (j_[1] + cp[1]) / 2
ev = box(ax, 0.60, ym, 0.19, ch, 'evalparser_run\n(code, vars)', GREEN_FILL, C['arrays'], fs=7.5, bold=True)
o1 = box(ax, 0.87, ym + 0.075, 0.13, ch * 0.85, 'SELECT or\nUPDATE', LIGHT, '#BDBDBD', fs=7.5)
o2 = box(ax, 0.87, ym - 0.06, 0.13, ch * 0.85, 'GROUP BY,\nHAVING …', LIGHT, '#BDBDBD', fs=7.5)
arrow(ax, right(t1), (j_[0], j_[1] + j_[3] * 0.7)); arrow(ax, right(t2), (j_[0], j_[1] + j_[3] * 0.3))
arrow(ax, right(t3), left(cp), color=C['per_row'])
arrow(ax, right(j_), (ev[0], ev[1] + ev[3] * 0.7)); arrow(ax, right(cp), (ev[0], ev[1] + ev[3] * 0.3), color=C['per_row'])
arrow(ax, (ev[0] + ev[2], ev[1] + ev[3] * 0.7), left(o1)); arrow(ax, (ev[0] + ev[2], ev[1] + ev[3] * 0.3), left(o2))
ax.text(0.39, j_[1] + ch + 0.01, 'variables of each row', ha='center', va='bottom', fontsize=7, color=GREY)
ax.text(0.39, cp[1] + ch + 0.01, 'compiled once per formula', ha='center', va='bottom', fontsize=7, color=GREY)
save(fig, 'fig06_dataflow')

# Fig. 2 tokens of expression 11
toks = [('field_a', 'i'), ('+', 'o'), ('(', 'p'), ('2', 'n'), ('*', 'o'), ('field_b', 'i'), ('-', 'o'), ('sin', 'f'), ('(', 'p'),
        ('field_c', 'i'), (')', 'p'), (')', 'p'), ('*', 'o'), ('4', 'n'), ('-', 'o'), ('field_a', 'i'), ('*', 'o'), ('7', 'n')]
kind = {'i': ('variable', C['precompiled'], 'white'), 'f': ('function', '#6A3D9A', 'white'), 'o': ('operator', C['per_row'], 'white'),
        'p': ('bracket', '#BDBDBD', INK), 'n': ('number', C['arrays'], 'white')}
fig, ax = canvas(1.15); H = 1.15 / W
widths = [0.018 + 0.0105 * len(t) for t, _ in toks]; g = (0.99 - sum(widths)) / (len(toks) - 1)
x = 0.003
for (t, k), w in zip(toks, widths):
    box(ax, x, 0.08, w, 0.05, t, kind[k][1], kind[k][1], fs=7.5, tc=kind[k][2]); x += w + g
xl = 0
for k in ['i', 'f', 'o', 'n', 'p']:
    ax.add_patch(plt.Rectangle((xl, 0.01), 0.018, 0.022, fc=kind[k][1], ec=kind[k][1]))
    ax.text(xl + 0.025, 0.021, kind[k][0], va='center', fontsize=7.5, color=INK); xl += 0.15
ax.text(0, H - 0.01, "Input ' field_a + (2 * field_b - sin( field_c))*4 - field_a * 7 ' gives 18 tokens",
        fontsize=8, va='top', color=INK)
save(fig, 'fig02_tokens')

# Fig. 3 expression tree and postfix code
fig, ax = canvas(2.75); H = 2.75 / W
N = {'m1': (0.40, 0.36, '-'), 'p1': (0.24, 0.29, '+'), 't3': (0.58, 0.29, '*'), 'a1': (0.10, 0.22, 'field_a'), 't2': (0.36, 0.22, '*'),
     'a2': (0.50, 0.22, 'field_a'), 'c7': (0.66, 0.22, '7'), 'm2': (0.28, 0.15, '-'), 'c4': (0.44, 0.15, '4'), 't1': (0.18, 0.08, '*'),
     's': (0.38, 0.08, 'sin'), 'c2': (0.09, 0.01, '2'), 'b': (0.25, 0.01, 'field_b'), 'c': (0.38, 0.01, 'field_c')}
E = [('m1', 'p1'), ('m1', 't3'), ('p1', 'a1'), ('p1', 't2'), ('t3', 'a2'), ('t3', 'c7'), ('t2', 'm2'), ('t2', 'c4'),
     ('m2', 't1'), ('m2', 's'), ('t1', 'c2'), ('t1', 'b'), ('s', 'c')]
for a, b in E:
    ax.plot([N[a][0], N[b][0]], [N[a][1] + 0.03, N[b][1] + 0.03], color='#BDBDBD', lw=1, zorder=1)
for k, (x, y, t) in N.items():
    k2 = 'o' if t in '+-*' else 'f' if t == 'sin' else 'n' if t[0].isdigit() else 'i'
    w = 0.03 + 0.0105 * len(t)
    box(ax, x - w / 2, y + 0.008, w, 0.044, t, kind[k2][1], kind[k2][1], fs=8, tc=kind[k2][2])
ax.text(0.73, 0.15, 'postfix code (ep_compile):', fontsize=8, color=GREY)
ax.text(0.73, 0.125, 'field_a  2  field_b  *\nfield_c  sin  -  4  *  +\nfield_a  7  *  -', fontsize=8, color=INK,
        family='monospace', va='top', linespacing=1.4)
save(fig, 'fig03_tree')

# Fig. 4 stack trace of expression 11, row 11
a_, b_, c_ = 1.83, 2.35, 1.99
prog = ['field_a', '2', 'field_b', '*', 'field_c', 'sin', '-', '4', '*', '+', 'field_a', '7', '*', '-']
st, depth, tops = [], [], []
for p in prog:
    if p == 'field_a': st.append(a_)
    elif p == 'field_b': st.append(b_)
    elif p == 'field_c': st.append(c_)
    elif p[0].isdigit(): st.append(float(p))
    elif p == 'sin': st[-1] = math.sin(st[-1])
    else:
        y = st.pop(); x = st.pop(); st.append({'*': x * y, '+': x + y, '-': x - y}[p])
    depth.append(len(st)); tops.append(st[-1])
fig, (a1, a2) = plt.subplots(2, 1, figsize=(W, 3.2), sharex=True, gridspec_kw={'height_ratios': [1, 1.4], 'hspace': 0.12})
idx = np.arange(1, len(prog) + 1)
a1.bar(idx, depth, color=C['precompiled'], width=0.55); a1.set_ylabel('stack depth'); a1.set_yticks([0, 1, 2, 3, 4])
a2.plot(idx, tops, color=C['per_row'], lw=1.5, marker='o', ms=4)
for i, v in zip(idx, tops):              # values in one row above the curve
    a2.text(i, max(tops) + 3.2, f'{v:.2f}', ha='center', va='bottom', fontsize=7, color=GREY)
a2.set_ylabel('value on top'); a2.set_ylim(min(tops) - 2, max(tops) + 6); a2.margins(x=0.03)
a2.set_xticks(idx); a2.set_xticklabels(prog, rotation=45, ha='right', family='monospace')
a2.set_xlabel('instruction executed')
panel_letter(a1, 'a'); panel_letter(a2, 'b')
save(fig, 'fig04_stack')

# Fig. 5 real powers of negative bases
xs = np.linspace(-8, 8, 801)
fig, ax = plt.subplots(figsize=(W, 2.4))
for f, lab, col, ls in [(np.sign(xs) * np.abs(xs) ** (1 / 3), r'$x^{1/3}$: p = 1 odd, negative for x < 0', C['precompiled'], '-'),
                        (np.abs(xs) ** (2 / 3), r'$x^{2/3}$: p = 2 even, positive for x < 0', C['per_row'], '--'),
                        (np.sign(xs) * np.abs(xs) ** 0.2, r'$x^{0.2} = x^{1/5}$', C['arrays'], ':')]:
    ax.plot(xs, f, color=col, lw=1.6, ls=ls, label=lab)
ax.axvspan(-8, 0, color=LIGHT, zorder=0)
ax.text(-7.8, 0.75, 'power(x, y) of PostgreSQL\nraises an error for x < 0', fontsize=7, color=GREY, va='center')
ax.set_xlabel('base x'); ax.set_ylabel('ep_power(x, y)'); ax.legend(loc='lower right', fontsize=7); ax.margins(0.03)
save(fig, 'fig05_power')

# Fig. 7 beam results (example 2)
beams = J('examples.json')['beams']
fig, (a1, a2) = plt.subplots(1, 2, figsize=(W, 2.3), gridspec_kw={'wspace': 0.35})
short = {'Steel S275': 'steel', 'Aluminium 6061-T6': 'alum.', 'Glulam GL24h': 'glulam'}
ids = [f"{b['beam_id']}\n{short[b['material']]}" for b in beams]
u = [b['util'] for b in beams]; d = [b['delta'] / (b['l'] / 250) for b in beams]
a1.bar(ids, u, color=[C['per_row'] if v > 1 else C['precompiled'] for v in u], width=0.55, hatch=[('//' if v > 1 else '') for v in u], edgecolor='white')
a1.axhline(1, color=GREY, ls='--', lw=1); a1.set_ylabel(r'stress utilisation σ / $f_y$'); a1.set_xlabel('beam')
a2.bar(ids, d, color=[C['per_row'] if v > 1 else C['arrays'] for v in d], width=0.55, hatch=[('//' if v > 1 else '') for v in d], edgecolor='white')
a2.axhline(1, color=GREY, ls='--', lw=1); a2.set_ylabel('deflection ratio δ / (L/250)'); a2.set_xlabel('beam')
panel_letter(a1, 'a'); panel_letter(a2, 'b')
save(fig, 'fig07_beams')

# Fig. 8 rows benchmark
R = J('bench_rows.json'); ns = np.array(sorted(int(k) for k in R))
fig, (a1, a2) = plt.subplots(1, 2, figsize=(W, 3.3), gridspec_kw={'wspace': 0.75, 'width_ratios': [1.15, 1]})
series = [('per_row', 'per_row', 'compile every row'), ('dynamic_sql', 'dynamic', 'dynamic SQL (EXECUTE)'),
          ('per_formula', 'per_formula', 'compile per formula'), ('precompiled', 'precompiled', 'stored code, JSONB'),
          ('precompiled_arrays', 'arrays', 'stored code, arrays'), ('application', 'application', 'application round trip'),
          ('native', 'native', 'hard-coded SQL')]
marks = dict(zip([s[0] for s in series], ['o', 's', 'D', '^', 'v', 'P', 'X']))
for key, col, lab in series:
    xs_, ys_ = [], []
    for n_ in ns:
        r = R[str(n_)]
        if key not in r: continue
        v = r[key]['total_ms'] if key == 'application' else r[key]
        xs_.append(n_); ys_.append(v)
    a1.plot(xs_, ys_, color=C[col], marker=marks[key], ms=3.5, lw=1.2, label=lab)
a1.set_xscale('log'); a1.set_yscale('log'); a1.set_xlabel('rows'); a1.set_ylabel('query time (ms)')
a1.set_xticks([1e3, 1e4, 1e5, 1e6]); a1.set_xticklabels(['1k', '10k', '100k', '1M'])
fig.legend(*a1.get_legend_handles_labels(), loc='lower center', ncol=4, fontsize=7, handlelength=1.6, bbox_to_anchor=(0.5, 0.0), columnspacing=1.2)
fig.subplots_adjust(bottom=0.3)
nmax = str(ns.max())
keys = ['native', 'jsonb_only', 'precompiled_arrays', 'precompiled', 'per_formula', 'per_row']
labs = ['hard-coded SQL', 'building JSONB only', 'stored code, arrays', 'stored code, JSONB', 'compile per formula', 'compile every row']
cols = [C['native'], C['jsonb'], C['arrays'], C['precompiled'], C['per_formula'], C['per_row']]
vals = [R[nmax][k] / int(nmax) * 1000 for k in keys]
a2.barh(range(len(keys)), vals, color=cols, height=0.6)
for i, v in enumerate(vals): a2.text(v * 1.15, i, f'{v:.2g}' if v < 10 else f'{v:.0f}', va='center', fontsize=7)
a2.set_xscale('log'); a2.set_xlim(0.05, 400); a2.set_yticks(range(len(keys))); a2.set_yticklabels(labs, fontsize=7)
a2.invert_yaxis(); a2.set_xlabel(f'µs per row ({int(nmax) // 1000000}M rows)')
panel_letter(a1, 'a'); panel_letter(a2, 'b')
save(fig, 'fig08_rows')

# Fig. 9 compile and run cost versus expression size
S = J('bench_sizes.json'); terms = [s for s in S if 'terms' in s]; deep = [s for s in S if 'depth' in s]
fig, (a1, a2) = plt.subplots(1, 2, figsize=(W, 2.9), gridspec_kw={'wspace': 0.38})
for data, mk, lab in [(terms, 'o', 'sum of k sin terms'), (deep, 's', 'k nested sin')]:
    tk = [s['tokens'] for s in data]
    a1.plot(tk, [s['t_comp'] for s in data], color=C['per_row'], marker=mk, ms=3.5, lw=1.1, label='ep_compile, ' + lab)
    a1.plot(tk, [s['t_run'] for s in data], color=C['precompiled'], marker=mk, ms=3.5, lw=1.1, ls='--', label='evalparser_run, ' + lab)
    a2.plot(tk, [s['instr'] for s in data], color=C['arrays'], marker=mk, ms=3.5, lw=1.1, label=lab)
a1.set_xscale('log'); a1.set_yscale('log'); a1.set_xlabel('tokens'); a1.set_ylabel('time per call (µs)')
fig.legend(*a1.get_legend_handles_labels(), loc='lower left', ncol=2, fontsize=7, bbox_to_anchor=(0.02, -0.01))
fig.subplots_adjust(bottom=0.3)
mx = max(s['tokens'] for s in S); a2.plot([1, mx], [1, mx], color=GREY, lw=0.8, ls=':')
a2.text(mx * 0.3, mx * 0.95, 'tokens = instructions', fontsize=7, color=GREY, ha='right', va='center')
a2.set_xscale('log'); a2.set_yscale('log'); a2.set_xlabel('tokens'); a2.set_ylabel('instructions after folding'); a2.legend(fontsize=7, loc='lower right')
panel_letter(a1, 'a'); panel_letter(a2, 'b')
save(fig, 'fig09_sizes')

# Fig. 10 variables, joins and table width (100 000 rows)
Vr, Jn, Wd = J('bench_variables.json'), J('bench_joins.json'), J('bench_wide.json')
fig, axs = plt.subplots(1, 3, figsize=(W, 2.8), gridspec_kw={'wspace': 0.42})
def us(ms): return ms / 100.0          # ms for 100 000 rows -> µs per row
spec = [('native', 'native', 'hard-coded SQL', 'X'), ('run_build', 'precompiled', 'jsonb_build_object', '^'),
        ('run_row', 'per_formula', 'to_jsonb(row)', 'D'), ('run_arrays', 'arrays', 'arrays', 'v')]
for key, col, lab, mk in spec:
    axs[0].plot([r['k'] for r in Vr], [us(r[key]) for r in Vr], color=C[col], marker=mk, ms=3.5, lw=1.1, label=lab)
axs[0].set_xticks([1, 16, 32, 48, 64])
axs[0].set_xlabel('variables in the formula'); axs[0].set_ylabel('µs per row')
spec_j = [('join_native', 'native', 'hard-coded SQL', 'X'), ('run_build', 'precompiled', 'jsonb_build_object', '^'),
          ('run_rowcat', 'per_formula', 'to_jsonb rows ||', 'D'), ('run_arrays', 'arrays', 'arrays', 'v')]
for key, col, lab, mk in spec_j:
    axs[1].plot([r['tables'] for r in Jn], [us(r[key]) for r in Jn], color=C[col], marker=mk, ms=3.5, lw=1.1, label=lab)
axs[1].set_xticks([1, 2, 3, 4]); axs[1].set_xlabel('joined tables (2 variables each)')
spec_w = [('native', 'native', 'hard-coded SQL', 'X'), ('run_selective', 'precompiled', 'jsonb_build_object', '^'),
          ('run_row', 'per_formula', 'to_jsonb(row)', 'D'), ('run_arrays', 'arrays', 'arrays', 'v')]
for key, col, lab, mk in spec_w:
    axs[2].plot([r['columns'] for r in Wd], [us(r[key]) for r in Wd], color=C[col], marker=mk, ms=3.5, lw=1.1, label=lab)
axs[2].set_xscale('log'); axs[2].set_xticks([3, 10, 50, 200]); axs[2].set_xticklabels(['3', '10', '50', '200'])
axs[2].set_xlabel('columns of the table (3 used)')
for a in axs: a.set_ylim(bottom=0); a.margins(x=0.05)
fig.legend(*axs[0].get_legend_handles_labels(), loc='lower center', ncol=4, fontsize=7, bbox_to_anchor=(0.5, -0.01))
fig.subplots_adjust(bottom=0.3)
for a, l in zip(axs, 'abc'): panel_letter(a, l)
save(fig, 'fig10_binding')

# Fig. 11 concurrency and parallel plans
Cc, Pp = J('bench_concurrency.json'), J('bench_parallel.json')
fig, (a1, a2) = plt.subplots(1, 2, figsize=(W, 2.5), gridspec_kw={'wspace': 0.4})
for mode, col, lab, mk in [('precompiled', 'precompiled', 'stored code', '^'), ('per_row', 'per_row', 'compile every row', 'o')]:
    rr = [r for r in Cc if r['mode'] == mode]
    a1.plot([r['clients'] for r in rr], [r['rows_per_s'] / 1000 for r in rr], color=C[col], marker=mk, ms=3.5, lw=1.2, label=lab)
a1.set_xscale('log', base=2); a1.set_xticks([1, 2, 4, 8]); a1.set_xticklabels(['1', '2', '4', '8'])
a1.set_xlabel('concurrent clients'); a1.set_ylabel('rows evaluated per s (k)'); a1.set_ylim(bottom=0); a1.legend(fontsize=7, loc='center right', bbox_to_anchor=(1.0, 0.72))
a1.axvline(2, color=GREY, lw=0.8, ls=':'); a1.text(2.1, a1.get_ylim()[1] * 0.45, 'number of\ncores', fontsize=7, color=GREY)
wk = [r['workers'] for r in Pp]
a2.plot(wk, [r['immutable'] / 1000 for r in Pp], color=C['immutable'], marker='^', ms=3.5, lw=1.2, label='immutable, JSONB')
a2.plot(wk, [r['immutable_arrays'] / 1000 for r in Pp], color=C['arrays'], marker='v', ms=3.5, lw=1.2, label='immutable, arrays')
a2.plot(wk, [r['volatile'] / 1000 for r in Pp], color=C['precompiled'], marker='s', ms=3.5, lw=1.2, ls='--', label='volatile (not parallel)')
a2.set_xticks([0, 1, 2]); a2.set_xlabel('parallel workers per gather'); a2.set_ylabel('time for 1M rows (s)'); a2.set_ylim(bottom=0)
a2.legend(fontsize=7, loc='lower left')
panel_letter(a1, 'a'); panel_letter(a2, 'b')
save(fig, 'fig11_concurrency')
print(json.dumps(checks))
