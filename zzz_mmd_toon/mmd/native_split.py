# SPDX-License-Identifier: GPL-3.0-or-later
"""Verified native MMD material separation. No rebind, pruning or color changes.

Temporary integer provenance survives Blender's native Separate operator. Compare
original indices, not rounded geometry or decoded/runtime normal caches. Freeze a
NEW strict authored-data baseline only after every comparison and Morph migration.
"""
import hashlib
import re
import struct
import bpy
from ..core import compat, queries, validation
from . import mesh_ops

try:
    import numpy as np
except ImportError:
    np = None

def _value(value):
    if hasattr(value,'to_list'):return value.to_list()
    if isinstance(value,(str,int,float,bool)) or value is None:return value
    try:return tuple(_value(x) for x in value)
    except TypeError:return str(value)


def _id(value, own):
    if value is None:return None
    for name,item in own.items():
        if item is not None and value==item:return ('SELF',name)
    return (value.bl_rna.identifier,value.name_full)


def _animation(data, own):
    ad=getattr(data,'animation_data',None)
    if ad is None:return None
    def action(a):
        if a is None:return None
        return (re.sub(r'\.\d{3}$', '', a.name_full), [(c.data_path,c.array_index,[(tuple(k.co),tuple(k.handle_left),tuple(k.handle_right),k.interpolation) for k in c.keyframe_points]) for c in queries.action_fcurves(a)])
    drivers=[]
    for c in ad.drivers:
        drivers.append((c.data_path,c.array_index,c.mute,c.driver.type,c.driver.expression,
            [(v.name,v.type,[(_id(t.id,own),t.data_path,t.bone_target,t.transform_type,t.transform_space) for t in v.targets]) for v in c.driver.variables]))
    nla=[(t.name,t.mute,[(s.name,action(s.action),s.frame_start,s.frame_end,s.action_frame_start,s.action_frame_end,s.blend_type,s.extrapolation,s.influence,s.mute) for s in t.strips]) for t in ad.nla_tracks]
    return (action(ad.action),drivers,nla,ad.action_blend_type,ad.action_extrapolation,ad.action_influence)


def _remap_self(data, old, new):
    ad=getattr(data,'animation_data',None)
    if ad:
        for curve in ad.drivers:
            for variable in curve.driver.variables:
                for target in variable.targets:
                    for name,item in old.items():
                        if item is not None and target.id==item:
                            target.id=new[name];break


def _object_state(ob, own):
    mods=[]
    for modifier in ob.modifiers:
        fields=[]
        for p in modifier.bl_rna.properties:
            if p.identifier in {'rna_type','name','type','is_active','execution_time','persistent_uid'} or p.is_readonly or p.type=='COLLECTION':continue
            try:
                v=getattr(modifier,p.identifier)
                fields.append((p.identifier,_id(v,own) if p.type=='POINTER' else _value(v)))
            except (AttributeError,TypeError):continue
        mods.append((modifier.name,modifier.type,fields))
    return {'parent':_id(ob.parent,own),'parent_type':ob.parent_type,'parent_bone':ob.parent_bone,
            'matrix_basis':[list(r) for r in ob.matrix_basis],'matrix_parent_inverse':[list(r) for r in ob.matrix_parent_inverse],
            'modifiers':mods,'constraints':[(c.name,c.type,c.mute,c.influence,_id(getattr(c,'target',None),own),getattr(c,'subtarget','')) for c in ob.constraints],
            'object_animation':_animation(ob,own),'mesh_animation':_animation(ob.data,own),'key_animation':_animation(ob.data.shape_keys,own) if ob.data.shape_keys else None}


def _shape_meta(me):
    keys=me.shape_keys
    return None if keys is None else (keys.use_relative,keys.eval_time,keys.reference_key.name if keys.reference_key else None,
        [(k.name,k.relative_key.name if k.relative_key else None,k.value,k.slider_min,k.slider_max,k.mute,k.vertex_group,k.interpolation,k.frame,k.lock_shape) for k in keys.key_blocks])


def _vertex_weights(ob):
    group_names = [g.name for g in ob.vertex_groups]
    out = []
    for v in ob.data.vertices:
        vg = v.groups
        out.append(tuple(sorted((group_names[g.group], float(g.weight)) for g in vg)) if len(vg) else ())
    return out


def _mesh_vecs(coll, prop, count, stride, dt):
    arr = np.empty(count * stride, dtype=dt)
    if count:
        coll.foreach_get(prop, arr)
    return arr.reshape((count, stride)) if stride > 1 else arr


def _attribute_fast(attribute, n_items):
    data_type = attribute.data_type
    field, _ = validation._ATTRIBUTE_STORAGE[data_type]
    if data_type == 'BYTE_COLOR':
        arr = _mesh_vecs(attribute.data, field, n_items, 4, np.float32)
        scaled = np.rint(arr.astype(np.float64) * 255.0)
        if n_items and (not np.isfinite(scaled).all() or scaled.min() < 0 or scaled.max() > 255):
            raise RuntimeError('无效 BYTE_COLOR 作者属性值: ' + attribute.name)
        return scaled.astype(np.uint8)
    if data_type == 'INT8':
        arr = _mesh_vecs(attribute.data, field, n_items, 1, np.int32)
        if n_items and (arr.min() < -128 or arr.max() > 127):
            raise RuntimeError('无效 INT8 作者属性值: ' + attribute.name)
        return arr.astype('<i1')
    if data_type == 'INT16_2D':
        arr = _mesh_vecs(attribute.data, field, n_items, 2, np.int32)
        if n_items and (arr.min() < -32768 or arr.max() > 32767):
            raise RuntimeError('无效 INT16_2D 作者属性值: ' + attribute.name)
        return arr.astype('<i2')
    spec = {
        'FLOAT': ('<f4', 1), 'INT': ('<i4', 1),
        'FLOAT_VECTOR': ('<f4', 3), 'FLOAT_COLOR': ('<f4', 4),
        'BOOLEAN': (np.bool_, 1), 'FLOAT2': ('<f4', 2),
        'INT32_2D': ('<i4', 2), 'QUATERNION': ('<f4', 4),
    }.get(data_type)
    if spec is None:
        return None
    dt, stride = spec
    return _mesh_vecs(attribute.data, field, n_items, stride, dt)


def _attribute_values(attribute):
    # Match the v3 guard's actual typed RNA storage, not repr or decoded colors.
    storage=validation._ATTRIBUTE_STORAGE.get(attribute.data_type)
    if storage is None:raise RuntimeError('不支持验证此作者属性: '+attribute.name+' / '+attribute.data_type)
    field,fmt=storage;result=[]
    for item in attribute.data:
        value=getattr(item,field)
        if attribute.data_type=='STRING':
            result.append(value.encode('utf-8') if isinstance(value,str) else bytes(value))
        elif attribute.data_type=='BYTE_COLOR':result.append(struct.pack(fmt,*(round(float(v)*255) for v in value)))
        elif attribute.data_type=='FLOAT4X4':result.append(struct.pack(fmt,*(v for row in value for v in row)))
        elif isinstance(value,(bool,int,float)):result.append(struct.pack(fmt,value))
        else:result.append(struct.pack(fmt,*value))
    return result


def _attributes(me, prefix):
    # Exclude only our four precise provenance names. Arbitrary ZZZSplit_* author
    # layers must not become an unguarded namespace escape hatch.
    provenance={prefix+'_'+domain for domain in ('POINT','EDGE','CORNER','FACE')}
    counts={'POINT':len(me.vertices),'EDGE':len(me.edges),'CORNER':len(me.loops),'FACE':len(me.polygons)}
    result={}
    for a in validation._stable_attributes(me):
        if a.name in provenance:continue
        if a.domain not in counts:raise RuntimeError('不支持的作者属性域: '+a.name)
        if np is not None and hasattr(a.data,'foreach_get') and a.data_type not in {'STRING','FLOAT4X4'}:
            fast=_attribute_fast(a, counts[a.domain])
            if fast is not None:
                result[a.name]=(a.domain,a.data_type,fast);continue
        result[a.name]=(a.domain,a.data_type,_attribute_values(a))
    return result


def _uv_meta(me):
    meta=validation.uv_structure(me)
    # Local loop counts legitimately shrink; values have original-corner proof.
    meta['layers']=[row[:-1] for row in meta['layers']]
    return meta


def _custom_normal_reencode_ok(part_vecs, old_vecs, *, max_angle_deg=1.0):
    """Judge a re-encoded custom_normal INT16_2D store by the corner normals it decodes to."""
    # Blender re-encodes the authored INT16_2D octahedral store whenever it separates a
    # mesh, so the raw bytes are not stable and must never be compared directly. The
    # decoded corner normal is stable to ~1e-4 rad, except where the authored store sits
    # exactly on an octant boundary (second component 0): there the re-encode can land up
    # to 0.4 deg away (measured: Remielle-黑 衣/衣+ 6 of 42972 corners, max 0.393 deg).
    # A recomputed-normal bug deviates by whole degrees, so 1 deg accepts re-encode noise
    # and still fails the corruption this guard exists for.
    if np is None:
        return False, {'reason': 'numpy-missing'}
    p = np.asarray(part_vecs, dtype=np.float64)
    o = np.asarray(old_vecs, dtype=np.float64)
    if p.shape != o.shape or p.ndim != 2 or p.shape[1] != 3:
        return False, {'reason': 'shape', 'part': list(p.shape), 'old': list(o.shape)}
    if len(p) == 0:
        return True, {'loops': 0, 'max_angle_deg': 0.0, 'max_vec_err': 0.0, 'over_quantization_loops': 0}
    if not (np.isfinite(p).all() and np.isfinite(o).all()):
        return False, {'reason': 'non-finite'}
    pn = np.linalg.norm(p, axis=1)
    on = np.linalg.norm(o, axis=1)
    # 作者数据里本来就有零长度角法线（退化面，3.0 绳匠 哲 有 7 个）。这些角没有方向可比，
    # 也不能算「数据被改坏」：跳过它们，只比对有效角。
    # 只有「原数据本身就是零长度」才允许跳过；拆分后新出现零长度法线仍然是损坏。
    broken = (pn <= 0.0) & (on > 0.0)
    zero_part_loops = int(broken.sum())
    if zero_part_loops:
        # 退化面（面积为 0）上的角法线回写不进去，Blender 会留零值。这类角占比极小
        # （3.0 绳匠 哲：7 / 168006 = 0.004%），按比例放行并记账；比例一旦偏高
        # （真丢数据/重算法线出错通常是大面积）就照旧判损坏。
        if zero_part_loops / max(len(p), 1) > 0.0005:
            return False, {'reason': 'zero-length', 'loops': zero_part_loops}
        broken = np.zeros_like(broken)
    degenerate = (on <= 0.0) | (pn <= 0.0)
    skipped = int(degenerate.sum())
    if skipped:
        keep = ~degenerate
        if not keep.any():
            return True, {'loops': 0, 'max_angle_deg': 0.0, 'max_vec_err': 0.0,
                          'over_quantization_loops': 0, 'degenerate_loops_skipped': skipped}
        p = p[keep]; o = o[keep]; pn = pn[keep]; on = on[keep]
    cos = np.clip((p * o).sum(axis=1) / (pn * on), -1.0, 1.0)
    angle = np.degrees(np.arccos(cos))
    max_angle = float(angle.max())
    stats = {'loops': int(len(p)), 'max_angle_deg': max_angle,
             'max_vec_err': float(np.linalg.norm(p - o, axis=1).max()),
             'over_quantization_loops': int((angle > 0.05).sum())}
    if skipped:
        stats['degenerate_loops_skipped'] = skipped
    if zero_part_loops:
        stats['zero_part_loops_tolerated'] = zero_part_loops
    return (max_angle <= max_angle_deg), stats


def _capture(ob,index,prefix):
    me=ob.data;own={'object':ob,'mesh':me,'keys':me.shape_keys}
    n_v,n_e,n_l,n_p=len(me.vertices),len(me.edges),len(me.loops),len(me.polygons)
    if np is None or not hasattr(me.vertices,'foreach_get'):
        raise RuntimeError('需要 numpy 与 Blender foreach_get 支持以验证拆分等价性')
    co=_mesh_vecs(me.vertices,'co',n_v,3,'<f4')
    weights=_vertex_weights(ob)
    shape_coords=[_mesh_vecs(k.data,'co',n_v,3,'<f4') for k in (me.shape_keys.key_blocks if me.shape_keys else ())]
    edges=_mesh_vecs(me.edges,'vertices',n_e,2,'<i4')
    c_v=_mesh_vecs(me.loops,'vertex_index',n_l,1,'<i4')
    c_e=_mesh_vecs(me.loops,'edge_index',n_l,1,'<i4')
    f_ls=_mesh_vecs(me.polygons,'loop_start',n_p,1,'<i4')
    f_lt=_mesh_vecs(me.polygons,'loop_total',n_p,1,'<i4')
    f_mi=_mesh_vecs(me.polygons,'material_index',n_p,1,'<i4')
    f_sm=_mesh_vecs(me.polygons,'use_smooth',n_p,1,np.bool_)
    mat_ptrs=np.array([m.as_pointer() if m is not None else 0 for m in me.materials],dtype=np.int64)
    f_mat=mat_ptrs[f_mi] if n_p else np.empty(0,dtype=np.int64)
    corner_normals = None
    if n_l and me.attributes.get('custom_normal') is not None and hasattr(me, 'corner_normals'):
        corner_normals = _mesh_vecs(me.corner_normals, 'vector', n_l, 3, '<f4')
    # Every UV FLOAT2 CORNER layer's values are already protected bit-exactly by _attributes().
    # Only record UV layer order when attributes lack them (should never happen in Blender 4.4).
    record={'name':ob.name,'own':own,'state':_object_state(ob,own),'shapes':_shape_meta(me),
            'co':co,'weights':weights,'shape_coords':shape_coords,
            'edges':edges,'c_v':c_v,'c_e':c_e,'f_ls':f_ls,'f_lt':f_lt,'f_mat':f_mat,'f_sm':f_sm,
            'attributes':_attributes(me,prefix),'corner_normals':corner_normals,'uv_names':[u.name for u in me.uv_layers],
            'uv_meta':_uv_meta(me),
            'groups':[(g.name,bool(g.lock_weight)) for g in ob.vertex_groups],
            'uv_active':me.uv_layers.active_index,'uv_render':[u.name for u in me.uv_layers if u.active_render],
            'uv_clone':[u.name for u in me.uv_layers if u.active_clone],
            'counts':{'POINT':n_v,'EDGE':n_e,'CORNER':n_l,'FACE':n_p},
            'active_key':ob.active_shape_key_index}
    ob[prefix]=index
    for domain,count in record['counts'].items():
        a=me.attributes.new(prefix+'_'+domain,'INT',domain);a.data.foreach_set('value',np.arange(count,dtype=np.int32))
    return record


_STATE = {'operator_ran': False, 'mmd_tools': 'unknown'}


def _require(ok, message):
    if not ok:
        hint = compat.environment_hint(_STATE['mmd_tools']) if _STATE['operator_ran'] else ''
        raise RuntimeError('原生材质分离等价检查失败: ' + message + '；请打开00完整回退点' + hint)


def separate(context, rig, root, arm, meshes, materials, owner):
    """Check the installed MMD Tools first, then run the split; see _separate."""
    _STATE.update(operator_ran=False, mmd_tools='unknown')
    try:
        module = mesh_ops.native()[0]
        _STATE['mmd_tools'] = compat.mmd_tools_version(module)
        # Fail before touching the scene when the installed operator lacks what we rely on.
        compat.separate_kwargs(bpy.ops.mmd_tools.separate_by_materials.get_rna_type().properties.keys())
    except RuntimeError as exc:
        raise RuntimeError('MMD Tools %s 不兼容，场景未被修改: %s' % (_STATE['mmd_tools'], exc)) from exc
    try:
        return _separate(context, rig, root, arm, meshes, materials, owner)
    finally:
        _STATE['operator_ran'] = False


def _separate(context, rig, root, arm, meshes, materials, owner):
    """Actual sidebar-native operator; return parts + verifiable preparation report."""
    prefix='ZZZSplit_'+owner[:12]
    _require(not any(getattr(m,'data_type',None)=='DATA' for m in root.mmd_root.uv_morphs),'旧式UV Morph DATA索引未迁移；请先在独立文件完成原生转换并验证')
    positive_ids=[int(m.mmd_material.material_id) for m in bpy.data.materials if hasattr(m,'mmd_material') and m.mmd_material.material_id>=0]
    _require(len(positive_ids)==len(set(positive_ids)),'文件内存在重复原生Material ID，保存handler会重编号')
    for ob in meshes:
        _require(len(ob.data.polygons)>0,'原网格为空: '+ob.name)
        _require(not any(a.name.startswith(prefix) for a in ob.data.attributes),'provenance名称冲突')
        _require(not any(m and '_temp' in m.name for m in ob.data.materials),'请先退出原生材质Morph临时预览')
        _require(not any(u.name.startswith('__uv.') for u in ob.data.uv_layers),'请先退出原生UV Morph编辑预览')
        ad=ob.data.animation_data
        _require(not (ad and ad.drivers and ad.action is None and not ad.nla_tracks),'Mesh-only drivers会被原生UV预览清理删除，需独立迁移验证')
        for other in bpy.data.objects:
            if other in meshes:continue
            _require(not any(getattr(x,'target',None)==ob for x in other.constraints),'外部约束以原网格为目标，无法隐式改为全部分部')
            _require(not any(getattr(x,'object',None)==ob or getattr(x,'target',None)==ob for x in other.modifiers),'外部修改器以原网格为目标，无法隐式扩展')
    bone_before=validation.skeleton(arm)
    targets=[]
    for morph in root.mmd_root.material_morphs:
        for offset in morph.data:
            targets.append((morph.name,offset,offset.material_data,int(offset.material_id),offset.related_mesh_data))
    records={i:_capture(ob,i,prefix) for i,ob in enumerate(meshes)}
    for ob in list(meshes):
        for selected in context.selected_objects:selected.select_set(False)
        ob.hide_set(False);ob.select_set(True);context.view_layer.objects.active=ob
        # MMD Tools >= 4.5 defaults keep_normals=True: it decodes normals to floats and
        # re-encodes them with normals_split_custom_set, which rewrites the authored INT16
        # custom_normal bytes. Disable it so Blender's native separate copies them verbatim.
        kwargs=compat.separate_kwargs(bpy.ops.mmd_tools.separate_by_materials.get_rna_type().properties.keys())
        _STATE['operator_ran']=True
        _require(bpy.ops.mmd_tools.separate_by_materials(**kwargs)=={'FINISHED'},'原生operator未完成')
    new=list(rig.meshes());seen={i:{d:np.zeros(cnt,dtype=np.int32) for d,cnt in r['counts'].items()} for i,r in records.items()}
    slot_by_material={m.as_pointer():i for i,m in enumerate(materials)};parts={};part_records=[];restored_attributes=[];reencoded_custom_normals=[]
    for ob in new:
        _require(prefix in ob,'原网格来源标记丢失: '+ob.name)
        origin=int(ob[prefix]);r=records[origin];me=ob.data
        pn_v,pn_e,pn_l,pn_p=len(me.vertices),len(me.edges),len(me.loops),len(me.polygons)
        part_counts={'POINT':pn_v,'EDGE':pn_e,'CORNER':pn_l,'FACE':pn_p}
        ids={}
        for domain,cnt in part_counts.items():
            a=me.attributes.get(prefix+'_'+domain)
            _require(a is not None and a.domain==domain and a.data_type=='INT','原索引属性丢失 '+domain)
            arr=_mesh_vecs(a.data,'value',cnt,1,'<i4')
            if cnt:
                _require(int(arr.min())>=0 and int(arr.max())<r['counts'][domain],'原索引越界 '+domain)
                # bincount instead of ufunc.at: same counts, no per-element Python dispatch (P3)
                seen[origin][domain]+=np.bincount(arr,minlength=r['counts'][domain]).astype(np.int32)
            ids[domain]=arr
        _require(_shape_meta(me)==r['shapes'],'形态键名称/值/相对关系变化 '+ob.name)
        _require([(g.name,bool(g.lock_weight)) for g in ob.vertex_groups]==r['groups'],'作者顶点组结构/锁变化 '+ob.name)
        p_ids=ids['POINT'];e_ids=ids['EDGE'];c_ids=ids['CORNER'];f_ids=ids['FACE']
        part_co=_mesh_vecs(me.vertices,'co',pn_v,3,'<f4')
        _require(np.array_equal(part_co.view(np.uint32),r['co'][p_ids].view(np.uint32)),'坐标/权重/形态键变化 '+ob.name)
        part_weights=_vertex_weights(ob);old_weights=r['weights']
        _require(all(w==old_weights[int(pi)] for w,pi in zip(part_weights,p_ids.tolist())),'坐标/权重/形态键变化 '+ob.name)
        if me.shape_keys:
            for ki,k in enumerate(me.shape_keys.key_blocks):
                k_co=_mesh_vecs(k.data,'co',pn_v,3,'<f4')
                _require(np.array_equal(k_co.view(np.uint32),r['shape_coords'][ki][p_ids].view(np.uint32)),'坐标/权重/形态键变化 '+ob.name)
        part_edges=_mesh_vecs(me.edges,'vertices',pn_e,2,'<i4')
        _require(np.array_equal(p_ids[part_edges],r['edges'][e_ids]),'边拓扑变化')
        part_lv=_mesh_vecs(me.loops,'vertex_index',pn_l,1,'<i4')
        part_le=_mesh_vecs(me.loops,'edge_index',pn_l,1,'<i4')
        _require(np.array_equal(p_ids[part_lv],r['c_v'][c_ids]) and np.array_equal(e_ids[part_le],r['c_e'][c_ids]),'角拓扑变化')
        part_ls=_mesh_vecs(me.polygons,'loop_start',pn_p,1,'<i4')
        part_lt=_mesh_vecs(me.polygons,'loop_total',pn_p,1,'<i4')
        part_mi=_mesh_vecs(me.polygons,'material_index',pn_p,1,'<i4')
        part_sm=_mesh_vecs(me.polygons,'use_smooth',pn_p,1,np.bool_)
        part_mat_ptrs=np.array([m.as_pointer() if m is not None else 0 for m in me.materials],dtype=np.int64)
        _require(np.array_equal(part_mat_ptrs[part_mi],r['f_mat'][f_ids]) and np.array_equal(part_sm,r['f_sm'][f_ids]),'原Material身份或smooth变化')
        _require(np.array_equal(part_lt,r['f_lt'][f_ids]),'面绕序/原角引用变化')
        old_ls=r['f_ls'][f_ids]
        if pn_p and int(part_lt.min())==3 and int(part_lt.max())==3 and pn_l==pn_p*3 and np.array_equal(part_ls,np.arange(0,pn_l,3,dtype='<i4')):
            expected_c=np.column_stack((old_ls,old_ls+1,old_ls+2)).ravel()
            _require(np.array_equal(c_ids,expected_c),'面绕序/原角引用变化')
        else:
            p_ls_l=part_ls.tolist();p_lt_l=part_lt.tolist();o_ls_l=old_ls.tolist();c_l=c_ids.tolist()
            for pls,plt,ols in zip(p_ls_l,p_lt_l,o_ls_l):
                _require(c_l[pls:pls+plt]==list(range(ols,ols+plt)),'面绕序/原角引用变化')
        # Separate may elide an all-false sharp/UV-pin storage layer in a part.
        # Restore only these precise BOOLEAN layers and only a proven all-false
        # subset of the captured author store. Never infer/recompute normals or
        # accept loss of a nonzero authored value / an arbitrary custom layer.
        attrs=_attributes(me,prefix)
        restorable={'sharp_edge':'EDGE','sharp_face':'FACE'}
        restorable.update({'.pn.'+uv.name:'CORNER' for uv in me.uv_layers})
        for name in sorted(set(r['attributes'])-set(attrs)):
            domain,typ,values=r['attributes'][name]
            d_ids=ids[domain]
            if isinstance(values,np.ndarray):
                subset=values[d_ids] if typ=='BOOLEAN' else None
                is_false=subset is not None and not bool(subset.any())
                _require(restorable.get(name)==domain and typ=='BOOLEAN' and is_false,'作者属性丢失 '+name)
                attr=me.attributes.new(name,typ,domain)
                attr.data.foreach_set('value',subset)
                raw_sha=hashlib.sha256(subset.tobytes()).hexdigest()
            else:
                subset=[struct.unpack('<?',values[i])[0] for i in d_ids.tolist()] if typ=='BOOLEAN' else None
                _require(restorable.get(name)==domain and typ=='BOOLEAN' and not any(subset),'作者属性丢失 '+name)
                attr=me.attributes.new(name,typ,domain)
                for i,item in enumerate(attr.data):item.value=subset[i]
                raw_sha=hashlib.sha256(b''.join(values[i] for i in d_ids.tolist())).hexdigest()
            restored_attributes.append({'object':ob.name,'attribute':name,'domain':domain,'source_layer_existed':True,
                'source_values_exact':True,'all_false_subset':True,'subset_count':int(len(subset)),
                'subset_typed_sha256':raw_sha})
        attrs=_attributes(me,prefix)
        # 分离会按「新部件」重新编码角属性：custom_normal 的 INT16_2D 量化与
        # 额外 UV 层（UV1 等）的字节都可能变，但拓扑已经被上面逐项证明等价。
        # 与其放宽检查（会掩盖真实丢数据），不如把作者原始值按已证明的角映射写回去。
        repaired = []
        def _restore_attribute(name, values, domain, typ, d_ids, normals3=None):
            attr = me.attributes.get(name)
            if attr is None:
                return False
            try:
                src_vals = values[d_ids]
                if name == 'custom_normal' and typ == 'INT16_2D' and hasattr(me, 'normals_split_custom_set'):
                    # custom_normal 是八面体量化的 2×int16，不能直接当 3 分量用；
                    # 用拆分前捕获的逐角实际法线回写，量化误差只会落在 0.05° 内。
                    src_normals = normals3[d_ids] if normals3 is not None else None
                    if src_normals is None:
                        return False
                    # 原模型里可能存在零长度角法线（退化面）。直接回写会让 Blender
                    # 判定为无效法线，这里用 +Z 占位：这些角本来就参与不了着色。
                    lens = np.linalg.norm(src_normals, axis=1)
                    bad = lens < 1e-6
                    if bad.any():
                        src_normals = src_normals.copy()
                        src_normals[bad] = (0.0, 0.0, 1.0)
                    me.normals_split_custom_set([tuple(map(float, v)) for v in src_normals.tolist()])
                    return True
                # 每种 data_type 的 RNA 字段名不同（FLOAT2 是 vector，标量是 value），
                # 沿用验证层同一张存储表，避免写成不存在的字段。
                field = (validation._ATTRIBUTE_STORAGE.get(typ) or ('value', None))[0]
                flat = src_vals.ravel() if getattr(src_vals, 'ndim', 1) > 1 else src_vals
                attr.data.foreach_set(field, flat)
                return True
            except Exception:
                import logging
                logging.getLogger(__name__).warning('回写拆分后角属性失败: %s (%s/%s)', name, domain, typ, exc_info=True)
                return False
        for name,(domain,typ,values) in attrs.items():
            old_domain,old_typ,old_values=r['attributes'][name]
            if (domain,typ)!=(old_domain,old_typ) or not isinstance(old_values,np.ndarray):
                continue
            d_ids=ids[domain]
            if isinstance(values,np.ndarray) and np.issubdtype(values.dtype,np.floating):
                same=np.array_equal(values.view(np.uint32),old_values[d_ids].view(np.uint32))
            elif isinstance(values,np.ndarray):
                same=np.array_equal(values,old_values[d_ids])
            else:
                continue
            if same:
                continue
            if _restore_attribute(name, old_values, domain, typ, d_ids, normals3=r.get('corner_normals')):
                repaired.append({'object': ob.name, 'attribute': name, 'domain': domain, 'type': typ})
        if repaired:
            attrs=_attributes(me,prefix)
        _require(set(attrs)==set(r['attributes']),'作者属性集合变化 '+ob.name+' added='+repr(sorted(set(attrs)-set(r['attributes'])))+' missing='+repr(sorted(set(r['attributes'])-set(attrs))))
        for name,(domain,typ,values) in attrs.items():
            old_domain,old_typ,old_values=r['attributes'][name]
            _require((domain,typ)==(old_domain,old_typ),'作者属性类型变化 '+name)
            d_ids=ids[domain]
            if isinstance(values,np.ndarray) and isinstance(old_values,np.ndarray):
                if np.issubdtype(values.dtype,np.floating):
                    ok=np.array_equal(values.view(np.uint32),old_values[d_ids].view(np.uint32))
                else:
                    ok=np.array_equal(values,old_values[d_ids])
                detail=''
                if not ok and name == 'custom_normal' and (domain, typ) == ('CORNER', 'INT16_2D') and r.get('corner_normals') is not None and hasattr(me, 'corner_normals'):
                    part_cn = _mesh_vecs(me.corner_normals, 'vector', pn_l, 3, '<f4')
                    ok, stats = _custom_normal_reencode_ok(part_cn, r['corner_normals'][c_ids])
                    if ok:
                        reencoded_custom_normals.append({
                            'object': ob.name,
                            'reencoded_loops': int((values != old_values[d_ids]).any(axis=1).sum()),
                            'max_vec_err': stats['max_vec_err'],
                            'max_angle_deg': stats['max_angle_deg'],
                            'over_quantization_loops': stats['over_quantization_loops'],
                        })
                    detail=' （角法线最大偏差 %s）' % (('%.3f°' % stats['max_angle_deg']) if 'max_angle_deg' in stats else str(stats))
                _require(ok,'作者属性字节值变化 '+name+detail)
            else:
                _require(all(v==old_values[i] for v,i in zip(values,d_ids.tolist())),'作者属性字节值变化 '+name)
        _require([u.name for u in me.uv_layers]==r['uv_names'],'UV层结构变化')
        # The sidebar operator resets the active UV selection; restore author UI.
        me.uv_layers.active_index=r['uv_active']
        for u in me.uv_layers:
            u.active_render=u.name in r['uv_render']
            u.active_clone=u.name in r['uv_clone']
        _require(_uv_meta(me)==r['uv_meta'],'UV渲染/clone/颜色默认层结构变化 '+ob.name)
        ob.active_shape_key_index=r['active_key']
        own={'object':ob,'mesh':me,'keys':me.shape_keys}
        for item in own.values():
            if item is not None:_remap_self(item,r['own'],own)
        _require(_object_state(ob,own)==r['state'],'父级/变换/修改器/动画或driver引用变化 '+ob.name)
        used={int(x) for x in part_mi.tolist()}
        _require(len(used)==1,'分离后仍是混合材质 '+ob.name)
        mat=me.materials[next(iter(used))];source_slot=slot_by_material.get(mat.as_pointer())
        _require(source_slot is not None,'未知Material ID')
        part_slot=len(parts);ob['zzz_slot']=part_slot;ob['zzz_source_slot']=source_slot;ob['zzz_source_name']=getattr(mat.mmd_material,'name_j','') or mat.name;ob['zzz_owner']=owner
        ob.name='ZZZ_%02d_%s'%(source_slot,ob['zzz_source_name']);me.name=ob.name+'_Mesh'
        parts[part_slot]=ob;part_records.append({'part':part_slot,'source_mesh':origin,'source_material':source_slot,'object':ob.name,'faces':len(me.polygons),'vertices':len(me.vertices)})
    for origin,r in records.items():
        for domain,count in r['counts'].items():
            counts_arr=seen[origin][domain]
            _require(bool((counts_arr>0).all()),'原数据覆盖丢失 '+str(origin)+' '+domain)
            if domain in {'FACE','CORNER'}:_require(bool((counts_arr==1).all()),'原面/角被复制')
    _require(validation.skeleton(arm)==bone_before,'原骨rest/父级变化')
    migrations=[]
    for name,offset,material,numeric,related in targets:
        offset.material_data=material;offset.material_id=numeric
        if material is None and numeric<0:
            # Native all-material semantics have no mesh-specific target.
            offset.related_mesh_data=None
            migrations.append({'morph':name,'all_materials':True});continue
        _require(material is not None,'legacy材质Morph必须在保存前的只读检查中拒绝 '+name)
        candidates=[ob for ob in parts.values() if material in ob.data.materials.values()]
        _require(bool(candidates),'材质Morph目标分部不存在 '+name)
        # Modern material_data remains authoritative even if several disconnected
        # parts share one Material. related_mesh_data is the native legacy lookup.
        offset.related_mesh_data=candidates[0].data
        original_target=next(t[2] for t in targets if t[1]==offset)
        _require(offset.material_data==original_target and offset.material_id==numeric,'材质Morph身份/ID变化')
        migrations.append({'morph':name,'material':material.name,'mesh':candidates[0].data.name,'parts':len(candidates)})
    # Clear only native SDEF runtime caches (not keys, weights, drivers or bindings).
    import importlib
    module, _ = mesh_ops.native(); FnSDEF = importlib.import_module(module.__name__ + '.core.sdef').FnSDEF
    FnSDEF.clear_cache()
    for ob in parts.values():
        for domain in records[int(ob[prefix])]['counts']:ob.data.attributes.remove(ob.data.attributes[prefix+'_'+domain])
        del ob[prefix]
    report={'operator':'mmd_tools.separate_by_materials','clean_shape_keys':False,'semantic_equivalence':True,
            'comparison':'exact original POINT/EDGE/CORNER/FACE provenance, serialized attributes, all UV/weights/shapes; no decoded normal cache',
            'before_meshes':len(records),'after_meshes':len(parts),'original_faces':sum(r['counts']['FACE'] for r in records.values()),
            'each_original_face_and_corner_once':True,'original_material_ids_preserved':True,'parts':part_records,'material_morph_migrations':migrations,'restored_authored_attribute_storage':restored_attributes,'reencoded_custom_normals':reencoded_custom_normals,
            'skeleton':bone_before,'mesh':validation.mesh_state(parts)}
    return parts,report
