import argparse
import json
from pathlib import Path
import tempfile
import types
import unittest
import run_resolution_evaluation as c


def report(res, observations):
    return {'inputs': {'frameIndices':[0, 2, 4], 'diagnosticStart':4, 'resolution':res, 'modelOutputShape':[3,res*3//4,res]}, 'inferenceSeconds':1.2, 'comparisons':{'DA3':{'status':'experimental_comparison_only', 'heldOutTrackCount':3, 'unscaledExtraViewErrors': observations, 'rawReprojectionPx':{'median':999., 'p90':999.}}}}


class Tests(unittest.TestCase):
    def test_uses_only_identical_track_view_pairs(self):
        a=report(280,[{'trackIndex':1,'frameIndex':5,'errorPx':2},{'trackIndex':2,'frameIndex':5,'errorPx':100}])
        b=report(504,[{'trackIndex':1,'frameIndex':5,'errorPx':1},{'trackIndex':3,'frameIndex':5,'errorPx':500}])
        r=c.summarize({280:a,504:b},[0,2,4],[5],{}, {280:3.,504:4.})
        self.assertEqual(r['commonObservations']['observationCount'],1)
        self.assertEqual(r['commonObservations']['rawReprojectionPx']['280']['median'],2)
        self.assertEqual(r['commonObservations']['rawReprojectionPx']['504']['median'],1)
        self.assertEqual(r['runs']['504']['actualDepthShape'],[3,378,504])
    def test_mismatch_and_duplicate_rejected(self):
        a=report(280,[{'trackIndex':1,'frameIndex':5,'errorPx':2}]); b=report(504,[])
        b['inputs']['frameIndices']=[0,3,4]
        with self.assertRaises(ValueError): c.summarize({280:a,504:b},[0,2,4],[5],{}, {280:3.,504:4.})
        a['comparisons']['DA3']['unscaledExtraViewErrors'] *= 2
        with self.assertRaises(ValueError): c.observation_map(a,{5})
    def test_empty_common_not_interpreted_as_success(self):
        a=report(280,[{'trackIndex':1,'frameIndex':5,'errorPx':2}]); b=report(504,[{'trackIndex':2,'frameIndex':5,'errorPx':2}])
        r=c.summarize({280:a,504:b},[0,2,4],[5],{}, {280:3.,504:4.})
        self.assertEqual(r['commonObservations']['observationCount'],0)
        self.assertNotIn('rawReprojectionPx',r['commonObservations'])
    def test_run_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); scan=root/'scan'; scan.mkdir(); weights=root/'weights';weights.mkdir()
            for file in (scan/'video.mp4',scan/'frame_metadata.json',weights/'model.safetensors',weights/'config.json',root/'depth.npy'): file.write_bytes(b'test')
            summary=root/'summary.json'; summary.write_text(json.dumps({'startFrame':4,'extraFrameIndices':[5],'tracks':[{'additionalViews':[{'frameIndex':5}]}]}))
            args=argparse.Namespace(scan_dir=scan,summary=summary,da2_depth=root/'depth.npy',weights=weights,indices=[0,2,4],output_dir=root/'out')
            seen=[]
            def runner(cmd,**kw):
                seen.append(cmd); res=int(cmd[cmd.index('--resolution')+1]); folder=Path(cmd[cmd.index('--output-dir')+1]); folder.mkdir()
                (folder/'comparison.json').write_text(json.dumps(report(res,[{'trackIndex':1,'frameIndex':5,'errorPx':res/280}])))
                (folder/'da3-depth.npz').write_bytes(b'fake')
                self.assertEqual(kw['env']['HF_HUB_OFFLINE'],'1')
                return types.SimpleNamespace(stdout='done',stderr='',returncode=0)
            out=c.run(args,runner); self.assertEqual(len(seen),2); self.assertEqual(out['commonObservations']['observationCount'],1)
            self.assertTrue((args.output_dir/'280'/'da3-depth.npz').is_file()); self.assertTrue((args.output_dir/'504'/'da3-depth.npz').is_file())
            self.assertTrue((args.output_dir/'resolution-comparison.json').exists())
            with self.assertRaises(ValueError): c.run(args,runner)
    def test_input_view_cannot_be_holdout(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); scan=root/'scan'; scan.mkdir(); weights=root/'weights';weights.mkdir()
            for file in (scan/'video.mp4',scan/'frame_metadata.json',weights/'model.safetensors',weights/'config.json',root/'depth.npy'): file.write_bytes(b'x')
            summary=root/'summary.json'; summary.write_text(json.dumps({'startFrame':4,'extraFrameIndices':[2],'tracks':[]}))
            args=argparse.Namespace(scan_dir=scan,summary=summary,da2_depth=root/'depth.npy',weights=weights,indices=[0,2,4],output_dir=root/'out')
            with self.assertRaises(ValueError): c.run(args)
            self.assertFalse(args.output_dir.exists())

if __name__ == '__main__': unittest.main()
