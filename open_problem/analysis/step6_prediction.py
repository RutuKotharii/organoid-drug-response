print("=== STEP 6: An independent prediction that could have failed ===\n")
print("If resistance is caused by a subclone carrying heterozygous MAP2K1 p.Q56P,")
print("then the fraction of cells SURVIVING maximum trametinib (= Emax) should equal")
print("the fraction of cells CARRYING the mutation (= 2 x VAF).")
print("These two numbers come from completely different instruments.\n")

cases = [("R1", 6, 10.0, 8, "VAF measured at P8, nearest snapshot"),
         ("R2", 8, 17.0, 8, "same passage as SEQ-031-P8"),
         ("R3", 17, 53.1, 56, "same passage as SEQ-031-P17"),
         ("R4", 18, 57.6, 56, "one passage after snapshot")]

print(f"{'run':<5}{'passage':<9}{'Emax (obs)':<13}{'2xVAF (pred)':<15}{'diff':<9}{'note'}")
print("-"*78)
for run,p,emax,pred,note in cases:
    print(f"{run:<5}{p:<9}{emax:<13.1f}{pred:<15}{emax-pred:<+9.1f}{note}")

print("\n-> Autumn end is close (within ~3 points). The spring end agrees in")
print("   DIRECTION only: 17% observed vs ~8% predicted is loose on small numbers.")
print("-> Supporting, not proof. 2xVAF assumes heterozygous + diploid at this")
print("   locus, and the packet has no copy-number data to check that.")

print("\n\n=== Sensitivity check: throw away the low-Z' plate ===\n")
print("R1 had Z'=0.36. Under the CURRENT rule (v1.4, pass if Z' >= 0.5) R1 would FAIL.")
print("Discard R1 entirely and keep only runs that pass today's bar:\n")
print("  Spring = R2 only : IC50 0.0606 uM (60.6 nM), Emax 17%  -> still clearly sensitive")
print("  Autumn = R3 + R4 : IC50 >1 uM,               Emax ~55% -> still clearly resistant")
print("  Remaining gap    : >=16.5-fold on IC50, +38 points on Emax")
print("\n-> The conclusion survives deleting the single most criticisable data point.")
