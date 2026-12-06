import numpy as np
import pandas as pd
from scipy.optimize import milp, Bounds, LinearConstraint
from datetime import date
from utils.advanced import ROUTES

def scenario(inventory, forecast, facilities, horizon=14, surge=1.0, blocked=None, delay=0, equity=1.0, seed=42):
    f=forecast.reset_index(drop=True).copy(); names=facilities.facility.tolist(); n=len(f)
    rng=np.random.default_rng(seed); means=f.daily_use.to_numpy()*surge
    draws=rng.poisson(means[None,None,:],size=(400,horizon,n)); demand=draws.mean(axis=0)
    batches=inventory.reset_index(drop=True).copy(); batches['life']=(pd.to_datetime(batches.expiry_date).dt.normalize()-pd.Timestamp(date.today())).dt.days
    pairs={(r.facility,r.medicine):i for i,r in f.iterrows()}; bpair=[pairs[(r.facility,r.medicine)] for r in batches.itertuples()]
    stock=np.array([max(0,r.quantity) if r.life>0 else 0 for r in batches.itertuples()]); usable=np.bincount(bpair,weights=stock,minlength=n)
    vulnerability=np.array([1+equity*(names.index(r.facility)/(max(1,len(names)-1))) for r in f.itertuples()]); reserve=f.minimum_reserve.to_numpy()
    risk=(draws.cumsum(axis=1)>=usable[None,None,:]).mean(axis=0)
    # Expiry-aware baseline consumption and donor surplus, conservatively reserve full horizon demand.
    surplus=np.maximum(0,np.floor(usable-demand.sum(axis=0)-reserve)); edges=[]
    for b,r in enumerate(batches.itertuples()):
        src=bpair[b]
        if stock[b]<=0 or surplus[src]<=0: continue
        for j,t in f.iterrows():
            if t.medicine!=r.medicine or j==src or usable[j]>=demand[:,j].sum(): continue
            if blocked and frozenset((r.facility,t.facility))==frozenset(blocked): continue
            km=int(ROUTES[names.index(r.facility),names.index(t.facility)]); eta=max(1,int(np.ceil(km/80)))+delay
            if eta>=horizon or r.life<=eta: continue
            cap=min(stock[b],surplus[src],np.floor(demand[eta:min(horizon,r.life),j].sum()))
            if cap>0: edges.append((b,src,j,eta,km,cap))
    def plan(transfer,purchase):
        e=edges if transfer else []; m=len(e); leads=np.array([int(facilities.set_index('facility').loc[r.facility,'lead_time_days'])+delay for r in f.itertuples()]); size=m+2*n
        c=np.r_[[.5+.02*x[4] for x in e],np.full(n,3.),100*vulnerability]; upper=np.r_[[x[5] for x in e],np.where((leads<horizon)&purchase,np.ceil(demand.sum(axis=0)),0),np.full(n,np.inf)]
        A=[]; lo=[]; hi=[]
        for b in range(len(batches)):
            row=np.zeros(size); row[:m]=[int(x[0]==b) for x in e]; A.append(row); lo.append(0); hi.append(stock[b])
        for j in range(n):
            row=np.zeros(size); row[:m]=[int(x[1]==j) for x in e]; A.append(row); lo.append(0); hi.append(surplus[j]); row=np.zeros(size); row[:m]=[int(x[2]==j) for x in e]; row[m+j]=1; row[m+n+j]=1; A.append(row); lo.append(max(0,demand[:,j].sum()-usable[j])); hi.append(np.inf)
        result=milp(c,integrality=np.r_[np.ones(m+n),np.zeros(n)],bounds=Bounds(np.zeros(size),upper),constraints=LinearConstraint(np.array(A),lo,hi),options={'time_limit':5})
        if not result.success: raise RuntimeError(result.message)
        q=np.rint(result.x[:m+n]).astype(int); return [(x,q[k]) for k,x in enumerate(e) if q[k]>0],q[m:],leads
    def run(label,transfer,purchase):
        moves,orders,leads=plan(transfer,purchase); qty=stock.copy(); life=batches.life.to_list(); owner=bpair.copy(); arrivals=[]; proposals=[]; cost=0
        for (b,s,j,eta,km,cap),q in moves:
            qty[b]-=q; arrivals.append((eta,j,q,life[b])); cost+=q*(.5+.02*km); proposals.append(dict(source=f.iloc[s].facility,destination=f.iloc[j].facility,medicine=f.iloc[j].medicine,batch=batches.iloc[b].batch,units=q,arrival_day=eta+1,distance_km=km))
        for j,q in enumerate(orders):
            if q: arrivals.append((leads[j],j,q,horizon+90)); cost+=3*q
        unmet=0.; waste=float(batches.loc[batches.life<=0,'quantity'].sum()); weighted=0.; records=[]
        for d in range(horizon):
            for eta,j,q,expiry in arrivals:
                if eta==d: qty=np.append(qty,q); owner.append(j); life.append(expiry)
            for b in range(len(qty)):
                if life[b]<=d: waste+=qty[b]; qty[b]=0
            for j in range(n):
                need=demand[d,j]
                for b in sorted((k for k in range(len(qty)) if owner[k]==j),key=lambda k:life[k]):
                    used=min(qty[b],need); qty[b]-=used; need-=used
                unmet+=need; weighted+=need*vulnerability[j]
            records.append(dict(policy=label,day=d+1,unmet=unmet,waste=waste))
        return dict(policy=label,unmet=unmet,waste=waste,cost=cost,weighted_unmet=weighted,score=100*weighted+waste+cost),records,proposals,orders
    results=[run('No intervention',False,False),run('Procurement',False,True),run('Redistribution',True,False),run('Hybrid',True,True)]
    risks=f[['facility','medicine']].copy(); risks['stockout_probability_7d']=risk[min(6,horizon-1)]; risks['illustrative_vulnerability']=vulnerability
    return pd.DataFrame([r[0] for r in results]),pd.DataFrame([x for r in results for x in r[1]]),{r[0]['policy']:pd.DataFrame(r[2]) for r in results},risks,{r[0]['policy']:f[['facility','medicine']].assign(order_units=r[3]) for r in results}
