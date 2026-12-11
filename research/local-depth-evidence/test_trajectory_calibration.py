import json
import math
import os
import subprocess
import sys
import struct
import tempfile
import unittest

from trajectory_calibration import evaluate, camera, project, read_depth, point_inside


def frame(x):
    return {'videoTime':x+1,'imageWidth':100,'imageHeight':80,'trackingState':'normal',
            'intrinsics':[[100,0,50],[0,100,40],[0,0,1]],
            'cameraToWorld':[[1,0,0,x],[0,1,0,0],[0,0,1,0],[0,0,0,1]]}


def fixture():
    md={'schemaVersion':1,'coordinateSystem':'arkit-world-y-up-meters','imageCoordinates':'captured-image-pixels', 'matrixLayout':'row-major','frames':[frame(0),frame(.1),frame(.2),frame(.3)]}
    src=camera(md['frames'][0]); tar=camera(md['frames'][2]); tar2=camera(md['frames'][3]); tracks=[]
    for x,y in [(35,20),(40,25),(70,20),(75,25),(35,50),(40,55),(70,50),(75,55)]:
        tracks.append({'sourcePixel':[x,y], 'geometricCandidate':True,'geometry':{'positiveDepth':True,'parallaxDegrees':5,'sourceAxialDepthMeters':2},'additionalViews':[{'frameIndex':2,'valid':True,'observedPixel':project(src,tar,[x,y],2)}, {'frameIndex':3,'valid':True,'observedPixel':project(src,tar2,[x,y],2)}]})
    return {'startFrame':0,'endFrame':1,'polygonPixels':[[1,1],[99,1],[99,79],[1,79]],'tracks':tracks},md


class Tests(unittest.TestCase):
    def test_correct_scale_and_extra_view_heldout(self):
        summary,md=fixture(); out=evaluate(summary,md,(80,100),lambda x,y:1.0)
        self.assertEqual(out['status'],'experimental_comparison_only')
        self.assertEqual(out['candidateScale'],2)
        self.assertEqual((out['trainTrackCount'],out['heldOutTrackCount']),(4,4))
        self.assertEqual(out['pairedExtraFrames'],[2,3]); self.assertEqual(out['pairedProjectedObservations'],8)
        self.assertGreater(out['rawReprojectionPx']['median'],0)
        self.assertAlmostEqual(out['scaledReprojectionPx']['p90'],0)
    def test_raw_observations_survive_scaled_projection_failure(self):
        summary, md = fixture()
        def model_depth(x, y):
            return 40.0 if ((x >= 50) == (y >= 40)) else 1.0
        out = evaluate(summary, md, (80, 100), model_depth)
        self.assertEqual(out['status'], 'insufficient_evidence')
        self.assertEqual(out['pairedProjectedObservations'], 0)
        self.assertEqual(len(out['unscaledExtraViewErrors']), 8)
        self.assertEqual({e['frameIndex'] for e in out['unscaledExtraViewErrors']}, {2, 3})

    def test_only_cap_or_cluster_not_enough(self):
        summary,md=fixture(); summary['tracks']=summary['tracks'][:2]
        self.assertEqual(evaluate(summary,md,(80,100),lambda x,y:1)['status'],'insufficient_evidence')
    def test_invalid_frame_or_dimension_fails_closed(self):
        s,m=fixture()
        with self.assertRaises(ValueError): evaluate(s,m,(100,80),lambda x,y:1)
        s['tracks'][0]['additionalViews'][0]['frameIndex']=99
        with self.assertRaises(ValueError): evaluate(s,m,(80,100),lambda x,y:1)
    def test_non_normal_extra_frame_fails(self):
        s,m=fixture(); m['frames'][2]['trackingState']='limited'
        with self.assertRaises(ValueError): evaluate(s,m,(80,100),lambda x,y:1)
    def test_rotation_must_be_rigid(self):
        s,m=fixture(); m['frames'][0]['cameraToWorld'][0][0]=2
        with self.assertRaises(ValueError): evaluate(s,m,(80,100),lambda x,y:1)
    def test_invalid_depth_is_not_an_anchor(self):
        s,m=fixture(); r=evaluate(s,m,(80,100),lambda x,y:None)
        self.assertEqual(r['status'],'insufficient_evidence'); self.assertEqual(r['skipCounts']['invalidModelDepth'],8)
    def test_npy_loading_and_reject_truncated(self):
        h=repr({'descr':'<f4','fortran_order':False,'shape':(2,2)}).encode('latin1')
        h += b' '*((16-(10+len(h)+1)%16)%16)+b'\n'
        body=b'\x93NUMPY\x01\x00'+struct.pack('<H',len(h))+h+struct.pack('<4f',1,2,3,4)
        with tempfile.TemporaryDirectory() as d:
            p=os.path.join(d,'depth.npy')
            with open(p,'wb') as f: f.write(body)
            shape,sample=read_depth(p); self.assertEqual(shape,(2,2)); self.assertEqual(sample(1,1),4)
            with open(p,'wb') as f: f.write(body[:-1])
            with self.assertRaises(ValueError): read_depth(p)
    def test_no_extra_view_evidence(self):
        s,m=fixture()
        for t in s['tracks']: t['additionalViews']=[]
        out=evaluate(s,m,(80,100),lambda x,y:1)
        self.assertEqual(out['status'],'insufficient_evidence')
    def test_cli_creates_report_once(self):
        summary,md=fixture()
        h=repr({'descr':'<f4','fortran_order':False,'shape':(80,100)}).encode('latin1')
        h += b' '*((16-(10+len(h)+1)%16)%16)+b'\n'
        body=b'\x93NUMPY\x01\x00'+struct.pack('<H',len(h))+h+struct.pack('<8000f',*([1.0]*8000))
        with tempfile.TemporaryDirectory() as d:
            a=os.path.join(d,'s.json'); b=os.path.join(d,'m.json'); c=os.path.join(d,'d.npy'); out=os.path.join(d,'report.json')
            with open(a,'w') as f: json.dump(summary,f)
            with open(b,'w') as f: json.dump(md,f)
            with open(c,'wb') as f: f.write(body)
            args=[sys.executable,'trajectory_calibration.py','--summary',a,'--metadata',b,'--depth',c,'--output',out]
            first=subprocess.run(args,capture_output=True,text=True); self.assertEqual(first.returncode,0,first.stderr)
            with open(out) as f: self.assertEqual(json.load(f)['candidateScale'],2)
            self.assertNotEqual(subprocess.run(args,capture_output=True).returncode,0)
    def test_duplicate_anchor_fails(self):
        s,m=fixture(); s['tracks'].append(s['tracks'][0])
        with self.assertRaises(ValueError): evaluate(s,m,(80,100),lambda x,y:1)
    def test_roi_boundary_counts_as_inside(self):
        self.assertTrue(point_inside([1,5],[[1,1],[9,1],[9,9],[1,9]]))
    def test_wrong_coordinate_convention_fails(self):
        s,m=fixture(); m['matrixLayout']='column-major'
        with self.assertRaises(ValueError): evaluate(s,m,(80,100),lambda x,y:1)

if __name__=='__main__': unittest.main()
