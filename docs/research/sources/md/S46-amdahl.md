Amdahl's law - Wikipedia
Jump to content
Main menu
Main menu
move to sidebar
hide
Navigation
Main page
Contents
Current events
Random article
About Wikipedia
Contact us
Contribute
Help
Learn to edit
Community portal
Recent changes
Upload file
Special pages
Search
Appearance
Donate
Create account
Personal tools
Donate
Create account
## Contents
move to sidebar
hide
(Top)
1
Definition
2
Derivation
Toggle Derivation subsection
2.1
Parallel programs
2.2
Serial programs
2.3
Optimizing the sequential part of parallel programs
2.4
Transforming sequential parts of parallel programs into parallelizable
3
Relation to the law of diminishing returns
4
See also
5
References
6
Further reading
7
External links
Toggle the table of contents
# Amdahl's law
28 languages
العربية
বাংলা
Català
Čeština
Deutsch
Español
Eesti
فارسی
Français
עברית
Hrvatski
Bahasa Indonesia
Italiano
日本語
한국어
Македонски
Nederlands
Polski
Português
Română
Русский
Slovenčina
Slovenščina
Српски / srpski
Türkçe
Українська
Tiếng Việt
中文
Edit links
Article
Talk
English
Read
Edit
View history
Save
Tools
Tools
move to sidebar
hide
Actions
Read
Edit
View history
Save
General
What links here
Related changes
Upload file
Permanent link
Page information
Cite this page
Get shortened URL
Switch to legacy parser
Print/export
Download as PDF
Printable version
In other projects
Wikimedia Commons
Wikidata item
Appearance
move to sidebar
hide
From Wikipedia, the free encyclopedia
Formula in computer architecture
Not to be confused with Dahl's law.
Amdahl's law demonstrates the theoretical maximum speedup of an overall system and the concept of diminishing returns. Plotted here is logarithmic parallelization vs linear speedup. If exactly 50% of the work can be parallelized, the best possible speedup is 2 times. If 95% of the work can be parallelized, the best possible speedup is 20 times. According to the law, even with an infinite number of processors, the speedup is constrained by the unparallelizable portion.
In computer architecture, Amdahl's law (or Amdahl's argument[1]) is a formula limiting the speedup of a task as resources are added to the system executing that task.
The law can be stated as[disputed – discuss]:
the overall performance improvement gained by optimizing a single part of a system is limited by the fraction of time that the improved part is actually used.[2]
It is named after computer scientist Gene Amdahl, and was presented at the American Federation of Information Processing Societies (AFIPS) Spring Joint Computer Conference in 1967.
Amdahl's law is often used in parallel computing to predict the theoretical speedup when using multiple processors.
## Definition
[edit]
In the context of Amdahl's law, speedup can be defined as:[3]
Speedup=Performance for the entire task when enhancements are appliedPerformance for the same task without those enhancements
or
Speedup=Execution time for the entire task without enhancementsExecution time for the same task when enhancements are applied
Amdahl's law can be formulated in the following way:[4]
Speedupoverall=1(1−timeoptimized)+timeoptimizedspeedupoptimized
where
Speedupoverall represents the total speedup of a program
Timeoptimized represents the proportion of time spent on the portion of the code where improvements are made
Speedupoptimized represents the extent of the improvement
The Speedupoverall is frequently much lower than one might expect. For instance, if a programmer enhances a part of the code that represents 10% of the total execution time (i.e. Timeoptimized of 0.10) and achieves a Speedupoptimized of 10,000, then Speedupoverall becomes 1.11 which means only 11% improvement in total speedup of the program. So, despite a massive improvement in one section, the overall benefit is quite small. In another example, if the programmer optimizes a section that accounts for 99% of the execution time (i.e. Timeoptimized of 0.99) with a speedup factor of 100 (i.e. Speedupoptimizedof 100), the Speedupoverall only reaches 50. This indicates that half of the potential performance gain (Speedupoverall will reach 100 if 100% of the execution time is covered) is lost due to the remaining 1% of execution time that was not improved.[4]
## Derivation
[edit]
A task executed by a system whose resources are improved compared to an initial similar system can be split up into two parts:
a part that does not benefit from the improvement of the resources of the system;
a part that benefits from the improvement of the resources of the system.
An example is a computer program that processes files. A part of that program may scan the directory of the disk and create a list of files internally in memory. After that, another part of the program passes each file to a separate thread for processing. The part that scans the directory and creates the file list cannot be sped up on a parallel computer, but the part that processes the files can.
The execution time of the whole task before the improvement of the resources of the system is denoted as T. It includes the execution time of the part that would not benefit from the improvement of the resources and the execution time of the one that would benefit from it. The fraction of the execution time of the task that would benefit from the improvement of the resources is denoted by p. The one concerning the part that would not benefit from it is therefore 1−p. Then:
T=(1−p)T+pT.
It is the execution of the part that benefits from the improvement of the resources that is accelerated by the factor s after the improvement of the resources. Consequently, the execution time of the part that does not benefit from it remains the same, while the part that benefits from it becomes:
psT.
The theoretical execution time T(s) of the whole task after the improvement of the resources is then:
T(s)=(1−p)T+psT.
Amdahl's law gives the theoretical speedup in latency of the execution of the whole task at fixed workload W, which yields
Slatency(s)=TWT(s)W=TT(s)=11−p+ps.
### Parallel programs
[edit]
If 30% of the execution time may be the subject of a speedup, p will be 0.3; if the improvement makes the affected part twice as fast, s will be 2. Amdahl's law states that the overall speedup of applying the improvement will be:
Slatency=11−p+ps=11−0.3+0.32=1.18.
For example, assume that we are given a serial task which is split into four consecutive parts, whose percentages of execution time are p1 = 0.11, p2 = 0.18, p3 = 0.23, and p4 = 0.48 respectively. Then we are told that the 1st part is not sped up, so s1 = 1, while the 2nd part is sped up 5 times, so s2 = 5, the 3rd part is sped up 20 times, so s3 = 20, and the 4th part is sped up 1.6 times, so s4 = 1.6. By using Amdahl's law, the overall speedup is
Slatency=1p1s1+p2s2+p3s3+p4s4=10.111+0.185+0.2320+0.481.6=2.19.
Notice how the 5 times and 20 times speedup on the 2nd and 3rd parts respectively don't have much effect on the overall speedup when the 4th part (48% of the execution time) is accelerated by only 1.6 times.
### Serial programs
[edit]
Assume that a task has two independent parts, A and B. Part B takes roughly 25% of the time of the whole computation. By working very hard, one may be able to make this part 5 times faster, but this reduces the time of the whole computation only slightly. In contrast, one may need to perform less work to make part A perform twice as fast. This will make the computation much faster than by optimizing part B, even though part B's speedup is greater in terms of the ratio, (5 times versus 2 times).
For example, with a serial program in two parts A and B for which TA = 3 s and TB = 1 s,
if part B is made to run 5 times faster, that is s = 5 and p = TB/(TA + TB) = 0.25, then Slatency=11−0.25+0.255=1.25;
if part A is made to run 2 times faster, that is s = 2 and p = TA/(TA + TB) = 0.75, then Slatency=11−0.75+0.752=1.60.
Therefore, making part A to run 2 times faster is better than making part B to run 5 times faster. The percentage improvement in speed can be calculated as
percentage improvement=100(1−1Slatency).
Improving part A by a factor of 2 will increase overall program speed by a factor of 1.60, which makes it 37.5% faster than the original computation.
However, improving part B by a factor of 5, which presumably requires more effort, will achieve an overall speedup factor of 1.25 only, which makes it 20% faster.
### Optimizing the sequential part of parallel programs
[edit]
If the non-parallelizable part is optimized by a factor of O, then
T(O,s)=(1−p)TO+psT.
It follows from Amdahl's law that the speedup due to parallelism is given by
Slatency(O,s)=T(O)T(O,s)=(1−p)1O+p1−pO+ps.
When s=1, we have Slatency(O,s)=1, meaning that the speedup is
measured with respect to the execution time after the non-parallelizable part is optimized.
When s=∞,
Slatency(O,∞)=T(O)T(O,s)=(1−p)1O+p1−pO+ps=1+p1−pO.
If 1−p=0.4, O=2 and s=5, then:
Slatency(O,s)=T(O)T(O,s)=0.412+0.60.42+0.65=2.5.
### Transforming sequential parts of parallel programs into parallelizable
[edit]
Next, we consider the case wherein the non-parallelizable part is reduced by a factor of O′, and the parallelizable part is correspondingly increased. Then
T′(O′,s)=1−pO′T+(1−1−pO′)Ts.
It follows from Amdahl's law that the speedup due to parallelism is given by
S'latency(O′,s)=T′(O′)T′(O′,s)=11−pO′+(1−1−pO′)1s.
## Relation to the law of diminishing returns
[edit]
Amdahl's law is often conflated with the law of diminishing returns, whereas only a special case of applying Amdahl's law demonstrates the law of diminishing returns. If one picks optimally (in terms of the achieved speedup) what is to be improved, then one will see monotonically decreasing improvements as one improves. However, if one picks non-optimally, after improving a sub-optimal component and moving on to improve a better component, one can see an increase in the return. Note that it is often rational to improve a system in an order that is "non-optimal" in this sense, given that some improvements are more difficult or require larger development time than others.
Amdahl's law does represent the law of diminishing returns if one is considering what sort of return one gets by adding more processors to a machine, if one is running a fixed-size computation that will use all available processors to their capacity. Each new processor added to the system will add less usable power than the previous one. Each time one doubles the number of processors the speedup ratio will diminish, as the total throughput heads toward the limit of 11−p.
This analysis neglects other potential bottlenecks such as memory bandwidth and I/O bandwidth. If these resources do not scale with the number of processors, then merely adding processors provides even lower returns.
An implication of Amdahl's law is that to speed up real applications which have both serial and parallel portions, heterogeneous computing techniques are required.[5] There are novel speedup and energy consumption models based on a more general representation of heterogeneity, referred to as the normal form heterogeneity, that support a wide range of heterogeneous many-core architectures. These modelling methods aim to predict system power efficiency and performance ranges, and facilitates research and development at the hardware and system software levels.[6][7]
## See also
[edit]
Gustafson's law
Universal Scalability Law
Analysis of parallel algorithms
Critical path method
Brooks's law
Koomey's law – Electronic hardware trend
Moore's law
List of eponymous laws
## References
[edit]
↑ Rodgers, David P. (June 1985). "Improvements in multiprocessor system design". ACM SIGARCH Computer Architecture News. 13 (3). New York, NY, USA: ACM: 225–231 [p. 226]. doi:10.1145/327070.327215. ISBN 0-8186-0634-7. ISSN 0163-5964. S2CID 7083878.{{cite journal}}: CS1 maint: periodical has ISBN (link)
↑ Reddy, Martin (2011). API Design for C++. Burlington, Massachusetts: Morgan Kaufmann Publishers. p. 210. doi:10.1016/C2010-0-65832-9. ISBN 978-0-12-385003-4. LCCN 2010039601. OCLC 666246330.
↑ Computer Architecture: A Quantitative Approach. Morgan Kaufmann. 2003. ISBN 978-81-7867-266-3.
1 2 Bakos, Jason D. (2016-01-01), "Chapter 2 - Multicore and data-level optimization: OpenMP and SIMD", in Bakos, Jason D. (ed.), Embedded Systems, Boston: Morgan Kaufmann, pp. 49–103, doi:10.1016/b978-0-12-800342-8.00002-x, ISBN 978-0-12-800342-8, retrieved 2024-11-18
↑ Hill, Mark D.; Marty, Michael R. (2008). "Amdahl's Law in the Multicore Era". Computer. 41 (7): 33–38. Bibcode:2008Compr..41g..33H. doi:10.1109/MC.2008.209.
↑ Rafiev, Ashur; Al-Hayanni, Mohammed A. N.; Xia, Fei; Shafik, Rishad; Romanovsky, Alexander; Yakovlev, Alex (2018-07-01). "Speedup and Power Scaling Models for Heterogeneous Many-Core Systems". IEEE Transactions on Multi-Scale Computing Systems. 4 (3): 436–449. Bibcode:2018ITMSC...4..436R. doi:10.1109/TMSCS.2018.2791531. ISSN 2332-7766. S2CID 52287374.
↑ Al-hayanni, Mohammed A. Noaman; Xia, Fei; Rafiev, Ashur; Romanovsky, Alexander; Shafik, Rishad; Yakovlev, Alex (July 2020). "Amdahl's law in the context of heterogeneous many-core systems – a survey". IET Computers & Digital Techniques. 14 (4): 133–148. doi:10.1049/iet-cdt.2018.5220. ISSN 1751-8601. S2CID 214415079.
## Further reading
[edit]
Amdahl, Gene M. (1967). "Validity of the single processor approach to achieving large scale computing capabilities" (PDF). Proceedings of the April 18-20, 1967, spring joint computer conference on - AFIPS '67 (Spring). pp. 483–485. doi:10.1145/1465482.1465560. S2CID 195607370.
## External links
[edit]
Wikimedia Commons has media related to Amdahl's law.
Gene M. Amdahl (1989), Oral history interview with Gene M. Amdahl, Charles Babbage Institute, University of Minnesota, hdl:11299/104341. Amdahl discusses his graduate work at the University of Wisconsin and his design of WISC. Discusses his role in the design of several computers for IBM including the STRETCH, IBM 701, and IBM 704. He discusses his work with Nathaniel Rochester and IBM's management of the design process. Mentions work with Ramo-Wooldridge, Aeronutronic, and Computer Sciences Corporation
"Amdahl's Law" by Joel F. Klein, Wolfram Demonstrations Project (2007)
Amdahl's Law in the Multicore Era (July 2008)
v
t
e
Computer laws
Amdahl's law
Bell's law
Brooks's law
Edholm's law
Grosch's law
Gustafson's law
Haitz's law
Huang's law
Koomey's law
Linus's law
Metcalfe's law
Moore's law
Moore's second law
Pollack's rule
Wirth's law
Semantically, a computer law is not a hard and fast law, but a rule of thumb, or axiom (postulation)
v
t
e
Parallel computing
General
Distributed computing
Parallel computing
Parallel algorithm
Massively parallel
Cloud computing
High-performance computing
Multiprocessing
Manycore processor
GPGPU
Computer network
Systolic array
Levels
Bit
Instruction
Thread
Task
Data
Memory
Loop
Pipeline
Multithreading
Temporal
Simultaneous (SMT)
Simultaneous and heterogenous
Speculative (SpMT)
Preemptive
Cooperative
Clustered multi-thread (CMT)
Hardware scout
Theory
PRAM model
PEM model
Analysis of parallel algorithms
Amdahl's law
Gustafson's law
Cost efficiency
Karp–Flatt metric
Slowdown
Speedup
Elements
Process
Thread
Fiber
Instruction window
Array
Coordination
Multiprocessing
Memory coherence
Cache coherence
Cache invalidation
Barrier
Synchronization
Application checkpointing
Programming
Stream processing
Dataflow programming
Models
Implicit parallelism
Explicit parallelism
Concurrency
Non-blocking algorithm
Hardware
Flynn's taxonomy
SISD
SIMD
Array processing (SIMT)
Pipelined processing
Associative processing
MISD
MIMD
Dataflow architecture
Pipelined processor
Superscalar processor
Vector processor
Multiprocessor
symmetric
asymmetric
Memory
shared
distributed
distributed shared
UMA
NUMA
COMA
Massively parallel computer
Computer cluster
Beowulf cluster
Grid computer
Hardware acceleration
APIs
Ateji PX
Boost
Chapel
HPX
Charm++
Cilk
Coarray Fortran
CUDA
Dryad
C++ AMP
Global Arrays
GPUOpen
MPI
OpenMP
OpenCL
OpenHMPP
OpenACC
Parallel Extensions
PVM
pthreads
RaftLib
ROCm
UPC
TBB
ZPL
Problems
Automatic parallelization
Cache stampede
Deadlock
Deterministic algorithm
Embarrassingly parallel
Parallel slowdown
Race condition
Software lockout
Scalability
Starvation
Algorithms
MapReduce
Matrix multiplication
Minimum spanning trees
All-pairs shortest path
Breadth-first search
SAT solvers
Single-source shortest path
Category: Parallel computing
Retrieved from "https://en.wikipedia.org/w/index.php?title=Amdahl%27s_law&oldid=1390382229"
Categories:
Analysis of parallel algorithms
Computer architecture statements
Hidden categories:
Articles with short description
Short description matches Wikidata
CS1 maint: periodical has ISBN
All accuracy disputes
Articles with disputed statements from November 2025
Commons category link from Wikidata
This page was last edited on 9 December 2026, at 04:33 (UTC).
Page was rendered with Parsoid.
Text is available under the Creative Commons Attribution-ShareAlike 4.0 License;
additional terms may apply. By using this site, you agree to the Terms of Use and Privacy Policy. Wikipedia® is a registered trademark of the Wikimedia Foundation, Inc., a non-profit organization.
Privacy policy
About Wikipedia
Disclaimers
Contact Wikipedia
Legal & safety contacts
Code of Conduct
Developers
Statistics
Mobile view
Search
Toggle the table of contents
Amdahl's law
28 languages
Add topic
