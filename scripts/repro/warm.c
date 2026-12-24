// Walk most of a guest's memory, one read per page, until a walk runs at native speed.
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <time.h>
static double now(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec/1e9;}
int main(int c,char**v){size_t n=(size_t)atol(v[1])<<20;double most=atof(v[2]),s=now();
 volatile char*p=mmap(0,n,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS|MAP_POPULATE,-1,0); if(p==MAP_FAILED)return 2;
 printf("populate %.2f s\n",now()-s);int quick=0;
 for(int k=1;now()-s<most;k++){double t=now();for(size_t i=0;i<n;i+=4096)(void)p[i];t=now()-t;
  if(k<6||k%20==0)printf("walk %d: %.3f s at %.1f s\n",k,t,now()-s);fflush(stdout);
  if(t<n/4096*2e-7){if(++quick==3){printf("warm after %d walks, %.1f s\n",k,now()-s);return 0;}}else quick=0;}
 puts("NOT WARM");return 1;}
