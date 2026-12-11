"""Sample Maya SDK curves adaptively in internal units for native evaluation."""
def native_samples(om,node,inputs):
    from maya.api import OpenMayaAnim as oma
    fn=oma.MFnAnimCurve(om.MSelectionList().add(node).getDependNode(0))
    if not fn.isUnitlessInput or not inputs:return None
    result=[]
    def segment(a,va,b,vb,depth=0):
        checks=[(a+(b-a)*f,va+(vb-va)*f) for f in (.25,.5,.75)]
        values=[float(fn.evaluate(x)) for x,_ in checks]
        if depth>=12 or max(abs(v-est) for v,(_,est) in zip(values,checks))<1e-5:
            result.append([a,va]);return
        mid=checks[1][0];vm=values[1];segment(a,va,mid,vm,depth+1);segment(mid,vm,b,vb,depth+1)
    for a,b in zip(inputs,inputs[1:]):segment(a,float(fn.evaluate(a)),b,float(fn.evaluate(b)))
    result.append([inputs[-1],float(fn.evaluate(inputs[-1]))]);return result
