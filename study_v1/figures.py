"""Run with existing host matplotlib, outside the frozen analysis environment."""
from pathlib import Path
import json
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

out=Path('results/research-study-prepared-v1');summary=json.loads(Path('results/research-development-study-v1/completed.json').read_text())
labels=['TF-IDF / IF','Linear TF / IF']+[m['method'].replace('-v1','') for m in summary['methods']]
values=[.5,.5]+[m['best_zero_healthy_recall'] for m in summary['methods']]
fig,ax=plt.subplots(figsize=(9,4.8));ax.barh(labels,values,color=['#aaaea9','#aaaea9','#316b59','#719481','#9ab2a2'])
ax.axvline(.8,color='#9b4933',linestyle='--',label='Declared development objective ≥ 0.8')
ax.set(xlim=(0,1.12),xlabel='Faulty development runs detected / 10 at zero healthy candidates',title='Development qualification; no held-out performance')
for i,x in enumerate(values):ax.text(x+.01,i,f'{round(x*10)}/10',va='center')
ax.legend(loc='lower left');fig.tight_layout()
for ext in ['svg','png']:
 p=out/f'development-recall.{ext}'
 if p.exists():raise FileExistsError(p)
 fig.savefig(p,dpi=180)
