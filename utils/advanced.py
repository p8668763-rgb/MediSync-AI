import numpy as np
import pandas as pd
import hashlib
import json
from datetime import date, timedelta
from sklearn.ensemble import RandomForestRegressor
from utils.engine import inventory_revision

def model_lab(history):
    rows=[]
    for (facility,medicine),g in history.groupby(['facility','medicine']):
        y=g.sort_values('day').units_used.to_numpy(dtype=float)
        X=np.array([[y[i-1],y[i-7:i].mean(),i%7] for i in range(7,len(y))]); target=y[7:]
        cut=len(target)-7
        if cut<5: continue
        model=RandomForestRegressor(n_estimators=40,max_depth=4,random_state=42,n_jobs=1).fit(X[:cut],target[:cut])
        pred=model.predict(X[cut:]); baseline=X[cut:,1]; actual=target[cut:]
        mae=lambda p: float(np.abs(p-actual).mean())
        rmse=lambda p: float(np.sqrt(np.mean((p-actual)**2)))
        rows.append(dict(facility=facility,medicine=medicine,rf_mae=mae(pred),baseline_mae=mae(baseline),rf_rmse=rmse(pred),baseline_rmse=rmse(baseline),selected='Random forest' if mae(pred)<mae(baseline) else 'Moving average'))
    return pd.DataFrame(rows)

# Synthetic route assumptions, not live road distances.
ROUTES=np.array([[0,45,55,75,85],[45,0,25,50,95],[55,25,0,35,80],[75,50,35,0,45],[85,95,80,45,0]])
def route_plan(inventory,forecast,facilities,max_km=100):
    names=facilities.facility.tolist(); rows=[]; revision=inventory_revision(inventory)
    for med,g in forecast.groupby('medicine'):
        surplus={r.facility:max(0,int(r.quantity-r.minimum_reserve-14*r.daily_use)) for r in g.itertuples()}
        batches=inventory[inventory.medicine==med].copy(); remaining=batches.quantity.astype(int).to_dict()
        for r in g[g.days_until_stockout<=7].sort_values('days_until_stockout').itertuples():
            need=max(0,int(np.ceil(10*r.daily_use+r.minimum_reserve-r.quantity)))
            candidates=[]
            for i,b in batches.iterrows():
                if b.facility==r.facility: continue
                km=int(ROUTES[names.index(b.facility),names.index(r.facility)]); eta=max(1,int(np.ceil(km/80)))
                expiry=(pd.Timestamp(b.expiry_date).date()-date.today()).days
                if km<=max_km and eta<r.days_until_stockout and expiry>max(14,eta+10): candidates.append((km,expiry,i,b,eta))
            for km,expiry,i,b,eta in sorted(candidates,key=lambda x:(x[0],x[1])):
                n=min(need,remaining[i],surplus[b.facility]);
                if n<=0: continue
                destination_quantity=int(r.quantity)
                source_quantity=int(b.quantity)
                canonical=json.dumps(dict(source=b.facility,destination=r.facility,medicine=med,batch=b.batch,suggested_units=n,inventory_revision=revision),sort_keys=True)
                transaction_id='TR-'+hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:16]
                rows.append(dict(transaction_id=transaction_id,inventory_revision=revision,medicine=med,source=b.facility,destination=r.facility,batch=b.batch,source_available_quantity=source_quantity,source_available_surplus=surplus[b.facility],destination_available_quantity=destination_quantity,suggested_units=n,destination_days_of_stock=r.days_until_stockout,source_expiry_days=expiry,distance_km=km,delivery_days=eta,estimated_cost_inr=100+8*km,reason=f'Synthetic route {km} km; arrival in {eta} day(s), donor retains reserve and 14-day demand.'))
                need-=n; remaining[i]-=n; surplus[b.facility]-=n
    return pd.DataFrame(rows,columns=['transaction_id','inventory_revision','medicine','source','destination','batch','source_available_quantity','source_available_surplus','destination_available_quantity','suggested_units','destination_days_of_stock','source_expiry_days','distance_km','delivery_days','estimated_cost_inr','reason'])

def simulate(inventory,forecast,plans,horizon=30,multiplier=1):
    output=[]
    for policy in ['No intervention','Redistribution']:
        stock=inventory.copy(); stock['expiry_date']=pd.to_datetime(stock.expiry_date).dt.date; stock['quantity']=stock.quantity.astype(float)
        arrivals=[]; unmet=expired=0.; shortage_days=0
        if policy=='Redistribution':
            for p in plans.itertuples():
                mask=(stock.facility==p.source)&(stock.medicine==p.medicine)&(stock.batch==p.batch)
                if mask.sum()!=1 or stock.loc[mask,'quantity'].iloc[0]<p.suggested_units: continue
                b=stock.loc[mask].iloc[0].copy(); stock.loc[mask,'quantity']-=p.suggested_units; b['facility']=p.destination; b['quantity']=p.suggested_units; arrivals.append((p.delivery_days,b))
        for day in range(horizon):
            for eta,b in arrivals:
                if eta==day: stock=pd.concat([stock,pd.DataFrame([b])],ignore_index=True)
            mask=stock.expiry_date<=date.today()+timedelta(days=day); expired+=stock.loc[mask,'quantity'].sum(); stock.loc[mask,'quantity']=0
            for r in forecast.itertuples():
                need=r.daily_use*multiplier
                for i in stock[(stock.facility==r.facility)&(stock.medicine==r.medicine)].sort_values('expiry_date').index:
                    used=min(need,stock.at[i,'quantity']); stock.at[i,'quantity']-=used; need-=used
                unmet+=need; shortage_days+=int(need>1e-8)
            output.append(dict(policy=policy,day=day+1,unmet_units=round(unmet,2),expired_units=round(expired,2),shortage_pair_days=shortage_days))
    return pd.DataFrame(output)
