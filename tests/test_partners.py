"""Public rule combinations and their conditional fee law. No game required."""
import math
import unittest

from sim99.economy import DATA, ROUNDS, stage
from sim99.partner_rules import compatible, distribution, random_law


class Partners(unittest.TestCase):
    def test_excluded_groups_and_explicit_exceptions(self):
        for a in range(1,20):
            self.assertFalse(compatible(a,a))
            for b in range(1,20):
                self.assertEqual(compatible(a,b),compatible(b,a))
        for pair in ((1,2),(3,4),(6,11),(11,8),(7,15),(9,19),(12,18)):
            self.assertFalse(compatible(*pair))
        for table in DATA["fam"].values():
            for row in table["pair"]:
                if not row["random"]:
                    self.assertTrue(compatible(*row["skills"]))

    def test_both_weighted_picks_are_replaced_on_failure(self):
        def make(k,w):
            return dict(skills=[k],weight=w,cost=100,scaling=0)
        rows=[make(9,2),make(19,3),make(8,1)]
        results,failure=random_law(rows,1,10)
        self.assertEqual(len(results),4)
        self.assertTrue(all(c==140 for _,c,_ in results))
        self.assertEqual({pair:round(p,4) for pair,_,p in results},
                         {(8,9):.2,(9,8):.2,(8,19):.3,(19,8):.3})
        self.assertAlmostEqual(failure,(26/36)**32)
        self.assertEqual(random_law(rows[:2],1,10),((),1.))

    def test_all_fights_both_fam_phases_and_different_pools(self):
        for n,row in enumerate(ROUNDS,1):
            goal=row["limit"]
            for b in (0,goal//2,goal-1):
                for pool in ((10,20),(10,20,50,60,80,90),(10,20,60,90,120)):
                    entries=distribution(stage(n),pool,b,goal)
                    for force in (False,True):
                        values=distribution(stage(n),pool,b,goal,force)
                        self.assertAlmostEqual(math.fsum(p for _,_,p in values),1.,places=12)
                        self.assertTrue(all(p>0 and c>=0 and (len(ids)==1 or compatible(*ids))
                                            for ids,c,p in values))
                        if force and any(len(ids)==2 for ids,_,_ in entries):
                            self.assertTrue(all(len(ids)==2 for ids,_,_ in values))
        with self.assertRaises(ValueError):
            distribution(1,(10,20),9,9)
