"""Validation and export of bounded native file observations.

The connector is the observer. This is not a trusted baseline or proof of
game runtime state, deployment ownership, or execution of a lost command.
"""
from pathlib import Path
from copy import deepcopy
import re
import time
from collections import Counter
from nexus_tab_installer.core.settings_transfer import write_new
from .manager_ordering import inventory_digest

MAX_ROWS=200
MAX_BYTES=256*1024**2
MAX_ENTRIES=20000
STATUSES=('same','different','missing','unknown','external')


def valid_relative(value):
    return (isinstance(value,str) and 0<len(value)<=300 and
        not any(ord(c)<32 or c in '\\:<>\"|?*' for c in value) and
        all(p not in ('','.','..') and p.rstrip(' .')==p and
            not re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])',p.split('.')[0],re.I)
            for p in value.split('/')))


def validate(report,q,mods):
    if (not isinstance(report,dict) or set(report)!={'version','scope','selected','partial','scanned','bytes_read',
            'deployment_pending','target_known','files'} or type(report['version']) is not int or report['version']!=1 or
        report['scope']!=('mo2_resolver' if q['manager']=='mo2' else 'vortex_relative') or
        report['selected']!=q['mod'] or type(report['partial']) is not bool or type(report['target_known']) is not bool or
        type(report['scanned']) is not int or not 0<=report['scanned']<=MAX_ENTRIES or
        type(report['bytes_read']) is not int or not 0<=report['bytes_read']<=MAX_BYTES or
        (report['deployment_pending'] is not None and type(report['deployment_pending']) is not bool) or
        (q['manager']=='mo2' and report['deployment_pending'] is not None) or
        not isinstance(report['files'],list) or len(report['files'])>MAX_ROWS or len(report['files'])>report['scanned']):
        raise ValueError('Invalid native file audit')
    if inventory_digest(mods)!=q.get('before_inventory'):raise ValueError('Inventory changed during file audit')
    known={m['id']:m for m in mods}
    selected=known.get(q['mod'])
    if (not selected or (selected['name'],selected['version'],selected['enabled'])!=(q['name'],q['version'],q['expected'])):
        raise ValueError('Selected mod changed')
    seen=set();rows=[]
    for row in report['files']:
        if (not isinstance(row,dict) or set(row)!={'path','size','status','provider','link','matches'} or
                not valid_relative(row['path']) or row['path'].casefold() in seen or
                type(row['size']) is not int or not 0<=row['size']<=2**53-1 or
                row['status'] not in STATUSES or type(row['link']) is not bool or
                not isinstance(row['matches'],list) or len(row['matches'])>8 or
                any(not isinstance(i,str) or i==selected['id'] or i not in known or not known[i]['enabled'] for i in row['matches']) or
                len(set(row['matches']))!=len(row['matches'])):
            raise ValueError('Invalid file observation')
        seen.add(row['path'].casefold())
        provider=row['provider'];status=row['status']
        if (provider is not None and (not isinstance(provider,str) or provider not in known or not known[provider]['enabled']) or
            row['link'] and status!='same' or
            not report['target_known'] and status!='unknown' or
            status not in ('same','different') and (provider is not None or row['matches']) or
            q['manager']=='mo2' and (row['matches'] or status=='missing' or
                (status in ('same','different'))!=(provider is not None)) or
            q['manager']=='vortex' and (provider is not None or status=='external')):
            raise ValueError('Inconsistent file observation')
        rows.append(dict(row,provider=known[provider]['name'] if provider is not None else None,
                         provider_selected=provider==selected['id'],matches=[known[i]['name'] for i in row['matches']]))
    return dict(report,files=rows,manager=q['manager'],selected_name=selected['name'],enabled=selected['enabled'],
                counts=dict(Counter(r['status'] for r in rows)),observed=int(time.time()))


def export(path,report):
    """Private local report: relative paths only, no absolute roots, names, IDs or hashes."""
    data={'format':'nexus-tab-native-file-audit-v1','manager':report['manager'],'scope':report['scope'],
          'enabled':report['enabled'],'observed':report['observed'],'partial':report['partial'],
          'scanned':report['scanned'],'bytes_read':report['bytes_read'],'target_known':report['target_known'],
          'deployment_pending':report['deployment_pending'],'counts':deepcopy(report['counts']),
          'execution_proven':False,'automatic_repair':False,
          'files':[{'path':r['path'],'size':r['size'],'status':r['status'],'same_object':r['link'],
                    'provider':'selected' if r['provider_selected'] else 'other' if r['provider'] is not None else 'unknown',
                    'matching_alternatives':len(r['matches'])} for r in report['files']]}
    return write_new(Path(path).absolute(),data,1024*1024)
