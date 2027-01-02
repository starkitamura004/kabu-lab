// 改修前（2027-01）のファンダメンタル判定。scripts/fundcheck.mjs が改修前後の比較に使う
function fundScoreOld(o){const F=o.F,q=F.q||[],n=q.length,last=q[n-1],ya=n>=5?q[n-5]:null,ax=[];
  const g=last&&ya?(last.rev/ya.rev-1):F.g,eA=(F.yr||[]).filter(x=>x.kind==='a'),eE=(F.yr||[]).filter(x=>x.kind==='e'),gN=eA.length&&eE.length?eE[0].rev/eA[eA.length-1].rev-1:null;
  if(g!=null&&isFinite(g)){let s=g>=.3?20:g>=.15?16:g>=.08?12:g>=.03?8:g>=0?5:1;s+=gN==null?2:gN>=.15?5:gN>=.05?3:gN>=0?1:0;ax.push(['成長性',Math.min(25,s),25,`売上 前年比 ${pct(g*100)}${gN!=null?`、今期予想 ${pct(gN*100)}`:''}`])}else ax.push(['成長性',null,25,'データ不足']);
  if(last&&last.gm!=null){const lv=last.gm>=.6?12:last.gm>=.4?9:last.gm>=.25?6:3,d=ya&&ya.gm!=null?(last.gm-ya.gm)*100:null;ax.push(['収益性',lv+(d==null?4:d>=2?8:d>=-2?5:2),20,`粗利率 ${Math.round(last.gm*100)}%${d!=null?`（前年比 ${(d>0?'+':'')+d.toFixed(1)}pt）`:''}`])}
  else{const e=last?last.gaap:null;ax.push(['収益性',e==null?null:e>0?12:3,20,e==null?'データ不足':e>0?'黒字（粗利率の開示なし）':'赤字'])}
  const wq=q.filter(x=>x.eest!=null&&x.eps!=null);if(wq.length){const lw=wq[wq.length-1],sp=surp(lw.eps,lw.eest),k4=wq.slice(-4),b4=k4.filter(x=>x.eps>=x.eest).length;let s=(sp>=5?10:sp>=0?7:2)+Math.round(b4/k4.length*10);const rs=last&&last.rest!=null?surp(last.rev,last.rest):null;if(rs!=null)s=Math.round(s*.8+(rs>=0?4:0));
    ax.push(['決算の質',Math.min(20,s),20,`EPS 予想比 ${pct(sp)}、直近${k4.length}回中${b4}回予想超え${rs!=null?`、売上 予想比 ${pct(rs)}`:''}`])}else ax.push(['決算の質',null,20,'予想データなし']);
  const ph=F.peHist||[],ap=ph.length?avg(ph.map(x=>x.v)):null,pf=S.filter(x=>x.sector===o.sector&&x.t!==o.t&&x.F&&x.F.fwd>0).map(x=>x.F.fwd).sort((a,b)=>a-b),pm=pf.length?pf[pf.length>>1]:null;
  /* 比べる物差しをそろえる：実績PERは過去の実績PERと、予想PERは同業の予想PERと */
  if(F.fwd>0){const rs=[F.perT>0&&ap>0?F.perT/ap:null,pm>0?F.fwd/pm:null].filter(v=>v!=null),r=rs.length?avg(rs):null,s=r==null?8:r<=.8?15:r<=1?11:r<=1.2?7:r<=1.5?4:1;
    ax.push(['割安度',s,15,[F.perT>0&&ap>0?`実績PER ${F.perT.toFixed(1)}倍（過去の平均 ${ap.toFixed(1)}倍）`:'',pm?`予想PER ${F.fwd.toFixed(1)}倍（同業の中央値 ${pm.toFixed(1)}倍）`:`予想PER ${F.fwd.toFixed(1)}倍`].filter(Boolean).join('、')])}else ax.push(['割安度',F.fwd==null?null:2,15,F.fwd==null?'データ不足':'予想利益が赤字'])
  const f4=q.slice(-4).map(x=>x.fcf),p4=n>=8?q.slice(-8,-4).map(x=>x.fcf):null;
  if(f4.length===4&&f4.every(v=>v!=null)){const fc=sum(f4),rv=sum(q.slice(-4).map(x=>x.rev)),pp=p4&&p4.every(v=>v!=null)?sum(p4):null;ax.push(['キャッシュ',(fc>0?5:0)+(fc/rv>.15?3:fc/rv>.05?1:0)+(pp==null?1:fc>pp?2:0),10,`直近12か月のフリーCF ${oku(fc)}（売上比 ${Math.round(fc/rv*100)}%）${pp!=null?`、前年 ${oku(pp)}`:''}`])}else ax.push(['キャッシュ',null,10,'データ不足']);
  const A=F.an;if(A&&A.mean){const up=(A.mean/o.last-1)*100;ax.push(['アナリスト',(up>=25?6:up>=10?4:up>=0?2:0)+(A.rt<2?4:A.rt<2.6?3:A.rt<3.2?1:0),10,`目標株価の平均まで ${pct(up)}、評価 ${A.rt.toFixed(2)}（${A.n}人）`])}else ax.push(['アナリスト',null,10,'データなし']);
  const av=ax.filter(a=>a[1]!=null),mx=sum(av.map(a=>a[2])),total=mx>=40?Math.round(sum(av.map(a=>a[1]))/mx*100):null;
  const fill=av.length/ax.length;return{ax,total,fill,nOk:av.length,nAll:ax.length,lab:total==null?'データ不足':fill<.7?'参考（データが欠けている）':total>=70?'良好（業績・評価とも強い）':total>=50?'標準':'弱め（注意点が多い）',partial:av.length<ax.length}}
