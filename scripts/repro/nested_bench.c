// Separates plain computing from memory access, to compare a guest with its host.
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <time.h>
static double now(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec/1e9;}
int main(void){
  double t=now(); volatile uint64_t x=1; for(uint64_t i=0;i<400000000ull;i++) x=x*6364136223846793005ull+1;
  printf("compute 400M steps        %8.3f s\n",now()-t); fflush(stdout);
  size_t n=256u<<20; unsigned char*p=mmap(0,n,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
  t=now(); for(size_t i=0;i<n;i+=4096)p[i]=1; printf("first touch of 256 MiB    %8.3f s\n",now()-t); fflush(stdout);
  for(int r=0;r<3;r++){t=now(); uint64_t s=88172645463325252ull,sum=0; for(int i=0;i<2000000;i++){s^=s<<13;s^=s>>7;s^=s<<17;sum+=p[s%n];}
    printf("2M random reads, pass %d   %8.3f s (%lu)\n",r+1,now()-t,(unsigned long)(sum&1)); fflush(stdout);}
  t=now(); for(int i=0;i<20000;i++){void*q=mmap(0,4096,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);*(char*)q=1;munmap(q,4096);}
  printf("20k map/touch/unmap       %8.3f s\n",now()-t);
}
