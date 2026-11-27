"""Run-level descriptive uncertainty; no independence claim for windows."""
import math

def wilson(successes,total,z=1.959963984540054):
    if type(total) is not int or type(successes) is not int or not 0<=successes<=total:raise ValueError('Invalid run counts')
    if total==0:return {'n':0,'successes':successes,'estimate':None,'lower':None,'upper':None}
    p=successes/total;den=1+z*z/total;center=(p+z*z/(2*total))/den
    half=z*math.sqrt(p*(1-p)/total+z*z/(4*total*total))/den
    return dict(n=total,successes=successes,estimate=p,lower=max(0,center-half),upper=min(1,center+half))
